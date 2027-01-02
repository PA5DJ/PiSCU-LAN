/*
 * VOACAP on the Pi: how likely a station is heard, all over the world.
 *
 *   piscu-voacap COEFFICIENTS name=value...
 *
 * Writes one record for each row of a grid of so many degrees ("step"), as it gets ready: the number of the row (0 = 90 S), then a byte for
 * each column from 180 W, 0 to 255 for a chance of 0 to 1. With part=1 parts=4 it does only each fourth row, from the second: one process
 * for each core. Only sums: no files but the coefficients, no network. It runs when nothing else wants the processor.
 *
 * The prediction itself is VOACAP's method 30, by NTIA/ITS (voacapl 16.1207W), through the Swift version by Matthew Morria (CC0,
 * github.com/morria/voacap) and the C# one of ShackAssistant. Names and array indices are those of the Fortran, so that they can be read side
 * by side: do not tidy them. Arrays count from one and have their indices the other way round. See NOTICE-VOACAP.txt.
 *
 * Build: gcc -O2 -ffp-contract=off -o piscu-voacap piscu-voacap.c -lm
 */
#define _GNU_SOURCE
#include <errno.h>
#include <math.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef __linux__
#include <sched.h>
#include <sys/resource.h>
#else
#include <fcntl.h>
#include <io.h>
#endif

/* An antenna as VOACAP sees it: the gain in dBi along the path and what it loses in heat (dB, negative), for each whole MHz. */
typedef struct {
    float gain[92][31]; /* [elevation + 1][MHz] */
    float loss[31];
    float low, high; /* MHz */
} Antenna;

typedef struct { float hp, ht; } Heights;
typedef struct { float up, north, east; } Field;
typedef struct { float rain, eff; } Gain;
typedef struct { float ch, ptot; } Convergence;
typedef struct { float low, high; } Deciles;
typedef struct { float xhops, cpsi, spsi; } HopGeometry;
typedef struct { float fm, su, sl, fmp, sup, slp; } SystemLoss;
typedef struct { float fa, dua, dla, dms, dus, dls; } NoiseFamily;

enum { l140, l145, l165, l176, l180, l225, l255, l265, l275, l305, l325, l340, l345, l350, l375, l400, done };

/* Not fmaxf: what is not a number has to stay visible. */
static inline float maxf(float a, float b) { return a != a || a > b ? a : b; }
static inline float minf(float a, float b) { return a != a || a < b ? a : b; }
static inline int maxi(int a, int b) { return a > b ? a : b; }
static inline int mini(int a, int b) { return a < b ? a : b; }
#define MAX(a, b) _Generic((a) + (b), int: maxi, float: maxf)(a, b)
#define MIN(a, b) _Generic((a) + (b), int: mini, float: minf)(a, b)
#define ABS(a) _Generic((a), int: abs, float: fabsf)(a)

/* Fortran's INT (toward zero) and SIGN (the size of the one with the sign of the other). */
static inline int fint(float x) { return x != x ? 0 : x >= 2147483648.0f ? 2147483647 : x < -2147483648.0f ? -2147483647 - 1 : (int)x; }
static inline float fsign(float a, float b) { return b >= 0 ? fabsf(a) : -fabsf(a); }

/* ------------------------------------------------------------------------ the state of one circuit: the COMMON blocks of the Fortran */

/* Constants (COMMON /CON/) */
static const float d2r = 0.01745329251f;
static const float pi = 3.1415926f;
static const float pi2 = 6.283185307f;
static const float pio2 = 1.570796326f;
static const float r2d = 57.295779513f;
static const float rz = 6370;
static const float vofl = 299.79246f;

/* Coefficients (COMMON /ONE/, /TWO/, /TWO_AB/, /FONE/) */

static int ikim[7][11];
/* ESLCOF, ESMCOF, ESUCOF, F2COF, FM3COF, ERCOF laid end to end, as the
 * Fortran EQUIVALENCE has them. */
static float cofion[2605];
static int ia[7] = {0, 1, 276, 703, 978, 1966, 2407};
static int ib[7] = {0, 5, 7, 5, 13, 9, 9};
static int icab[7] = {0, 1, 56, 117, 172, 248, 297};
static float ab[319];
static float f2d[7][7][17];
static float p[9][17][30];
static float abp[10][3];
static float dud[6][13][6];
static float fam[13][15];
static float sys[7][17][10];
static float perr[7][5][10];
static float anew[4];
static float bnew[4];
static float achi[3];
static float bchi[3];
static float gamma_[7];

/* Path geometry (COMMON /DON/) */
static float alatd = 0, amin = 0.05236f, amind = 3;
static float btr = 0, btrd = 0, dlong = 0;
static float gcd = 0, gcdkm = 0;
static float tlat = 0, tlatd = 0, tlong = 0, tlongd = 0;
static float rsn = 1, rlat = 0, rlatd = 0;
static float rlong = 0, rlongd = 0, brtd = 0;
static float ssn = 0;
static float d90r = 0, d50r = 0, d10r = 0;
/* Geomagnetic north pole. voacapl falls back to these 1960-epoch values, so they are used here too. */
static float gMagneticLat = 78.5f, gMagneticLon = -69.0f;

/* Sample areas (COMMON /RON/, /GEOG/, /MFAC/, /ES/, /PSCA/) */
static float clat[6];
static float clong[6];
static float glat[6];
static float rd[6];
static float fi[6][4];
static float yi[6][4];
static float hi[6][4];
static float hprim[6][31];
static float htrue[6][31];
static float fvert[6][31];
static float afac[6][31];
static int km = 1;
static int kfx = 1;
static float htr[4][51];
static float fnsq[4][51];
static float gyz[6];
static float rat[6];
static float gmdip[6];
static float clck[6];
static float abiy[6];
static float artic[6];
static float sigpat[6] = {0, 0.001f, 0.001f, 0.001f, 0.001f, 0.001f};
static float epspat[6] = {0, 4, 4, 4, 4, 4};
static float f2m3[6];
static float hpf2[6];
static float zenang[6];
static float zenmax[6];
static float fsecv[4];
static float fs[6][4];
static float hs[6];
static float psc[5] = {0, 1, 1, 1, 0.7f};

/* Time (COMMON /TIME/, /SSP/, /ION/) */
static int it = 1;
static float gmt = 0;
static float utime[25];
static float gmtr = 0;
static float xlmt[25];
static int month = 0;
/* Latitude of the subsolar point at the start and end of each month. */
static const float sun[] = {-23.05f, -17.31f, -17.30f, -7.89f, -7.88f, 4.21f, 4.26f, 14.83f, 14.84f, 21.93f, 21.93f, 23.45f, 23.15f, 18.23f, 18.20f, 8.68f, 8.55f, -2.86f, -2.90f, -14.16f, -14.20f, -21.68f, -21.66f, -23.45f};
static int lufp = 90;
/* Man-made noise at 3 MHz, as a positive number of dB below 1 W. */
static int noise = 145;
/* 1 selects the long way round the great circle. */
static int npsl = 0;

/* Elevation scan (COMMON /RAYS/) */
static float ang[41] = {0, 0, 0.5f, 1.0f, 2.0f, 3.0f, 4.0f, 5.0f, 6.0f, 8.0f, 10.0f, 12.0f, 14, 16, 18, 20, 22, 24, 26, 28, 30, 32, 34, 36, 38, 40, 42, 44, 46, 48, 50, 52, 54, 56, 60, 65, 70, 75, 80, 85, 89.99f};
/* Oblique frequency in kHz for each elevation angle, ionogram point and control point. */
static int ifob[6][31][41];
static int nang = 0;

/* Gaussian integration (COMMON /DATR/) */
static float xt[21] = {0, 0.0387724175f, 0.1160840707f, 0.1926975807f, 0.2681521850f, 0.3419940908f, 0.4137792043f, 0.4830758017f, 0.5494671251f, 0.6125538897f, 0.6719566846f, 0.7273182552f, 0.7783056514f, 0.8246122308f, 0.8659595032f, 0.9020988070f, 0.9328128083f, 0.9579168192f, 0.9772599500f, 0.9907262387f, 0.9982377097f};
static float wt[21] = {0, 0.0775059480f, 0.0770398182f, 0.0761103619f, 0.0747231691f, 0.0728865824f, 0.0706116474f, 0.0679120458f, 0.0648040135f, 0.0613062425f, 0.0574397691f, 0.0532278470f, 0.0486958076f, 0.0438709082f, 0.0387821680f, 0.0334601953f, 0.0279370070f, 0.0222458492f, 0.0164210584f, 0.0104982845f, 0.0045212771f};
enum { nt = 20 };
enum { npl = 1 };
static const float xnpl = 1;
static const float twdiv = 0.5f;

/* Circuit MUFs (COMMON /MUFS/) */
static float emuf[25];
static float f1muf[25];
static float f2muf[25];
static float esmuf[25];
static float allmuf[25];
static float fot[25];
static float hpf[25];
static float angmuf[25];
static int modmuf = 0;
static float sigl[5];
static float sigu[5];
static float delmuf[5];
static float hpmuf[5];
static float htmuf[5];
static float fvmuf[5];
static float afmuf[5];
static float yfot[5];
static float yhpf[5];
static float ymuf[5];
static int nhopmf[5];

/* Frequencies (COMMON /FRQ/) */
static float frel[30];
static float freq = 0;
static int jmode = 0;
static int itxrcp[3];

/* Noise (COMMON /ANOIS/) */
static float atnu = -204, atny = -204, cc = 1, tm = 1;
static float rcnse = -204, du = 9, dl = 4, sigm = 1.5f;
static float sxgu = 1, sxgl = 1;
static int kj = 1;
static int jk = 1;

/* System loss and reliability terms (COMMON /TON/) */
static float adj = 1, ads = 1, gnos = 1;
static float sl = 1, sls = 1, su = 1, sus = 1;
static float xnoise = 1, znoise = -204;

/* Signal distribution (COMMON /SIGD/) */
static float dsl = 0, asm_ = 0, dsu = 0, aglat = 0;
static float dslf = 0, dsuf = 0, acav = 0, feav = 0;
static float afe = 0, bfe = 0, hnu = 0, htloss = 0, xnuz = 0, xve = 0;

/* Candidate modes for one hop count (COMMON /ZON/) */
static float abps[8];
static float crel[8];
static float eff[8];
static float fldst[8];
static float grlos[8];
static float hn[8];
static float hp[8];
static float prob[8];
static float rely[8];
static float rgain[8];
static float sigpow[8];
static float sn[8];
static float spro[8];
static float tgain[8];
static float timed[8];
static float tloss[8];
static float b[8];
static float fslos[8];
static float adv[8];
static float obf[8];
static float tllow[8];
static float tlhgh[8];
static int nmode[8];

/* Every mode found for one frequency (COMMON /allMODE/) */
static float zabps[21];
static float zcrel[21];
static float zfldst[21];
static float zhn[21];
static float zhp[21];
static float zprob[21];
static float zrely[21];
static float zrgain[21];
static float zsigpow[21];
static float zsn[21];
static float zspro[21];
static float ztgain[21];
static float ztimed[21];
static float ztloss[21];
static float zb[21];
static float zfslos[21];
static float zgrlos[21];
static float zadv[21];
static float zobf[21];
static int iznmode[23];
static float ztllow[21];
static float ztlhgh[21];
static float zeff[21];
static int nrel = 1;
static int nmmod = 1;

/* Results by frequency (COMMON /SON/) */
static float angle[14];
static float angler[14];
static float cprob[14];
static float dblos[14];
static float dblosl[14];
static float dblosu[14];
static float dbu[14];
static float delay[14];
static float dbw[14];
static int nhp[14];
static float xnynois[14];
static float probmp[14];
static float reliab[14];
static float sndb[14];
static float snpr[14];
static float snrlw[14];
static float snrup[14];
static float sprob[14];
static float vhigh[14];
static float rneff[14];
/* "S" short path, "L" long path, "M" smoothed between the two. */
static char mdl[14];
/* Layer of the most reliable mode at each end (1 E, 2 F1, 3 F2, 4 Es, 5 none). */
static int mode[14];
static int moder[14];
static float gaint[14];
static float gainr[14];
static float snxx[14];

/* Reflectrix (COMMON /REFLX/) */
static float delfx[4][46];
static float hpflx[4][46];
static float htflx[4][46];
static float gdflx[4][46];
static float fvflx[4][46];
static float dskpkm[4];
static float delskp[4];
static float hpskp[4];
static float htskp[4];
static float dmaxkm[4];
static float fvskp[4];
static int iskp[4];
static int imode[4][46];
static float afflx[4][46];
static float delpen[6][4];
static float gml[4][46];
static float fhp[4][46];

/* Modes for one hop (COMMON /MODES/) */
static float ghop = 0;
static float delmod[4][7];
static float hpmod[4][7];
static float htmod[4][7];
static float fvmod[4][7];
static float afmod[4][7];
static int itmod[4][7];

/* Long path (COMMON /LPATH/, /LOSX/) */
/* Shorter than this VOACAP's short path model, longer the other one. */
static float gcdlng = 10000;
static float txrgml[3][46];
static float delopt = 3, gmin = 3, ymin = 0.1f;
static int ltxrgm[3] = {0, 1, 1};
static float andvx[4][46];
static float advx[4][46];
static float aofx[4][46];
static float grlosx[4][46];
static float tgainx[4][46];
static float efflp[46];
static int iaftxr[4];

/* Control
 * 121 selects smoothing between the short and long path models (method 30). */
static int mspec = 121;
static int ipfg = 100;

/* Antennas and power (COMMON /CANTENNA/, /PANTENNA/) */
static const Antenna *txAntenna;
static const Antenna *rxAntenna;
/* Transmitter power in dBW. */
static float pwrdba = 30;

/* Deviative loss coefficient left over from the last E-layer step of ALOSFV. */
static float alosfvCF = 0;

static float magvar(float cenlat, float cenlg, int ii);
static Field magfin(float lat, float lon, float height);
static float noisy(int kj, float xla, float ceg);
static void ef1var(float cycen, int ii);
static void versy(int kik, int lik, int ii);
static void regmod(void);

/* The latitude under the sun at the start (1) and the end (2) of a month. */
static float sunLat(int i, int m) { return sun[(m - 1) * 2 + i - 1]; }

/* ------------------------------------------------------------------------ the coefficients: the monthly maps of the ionosphere and the noise (CCIR) */

/* A month of the file, made from VOACAP's coeffNN.asc and fof2CCIR.asc. Little endian, as every Pi. */
typedef struct {
    int ikim[60];
    float dud[300], fam[168], sys[864], fakp[2784], fakabp[12], xfm3cf[882], fone[10], fakmap[464], abmap[6], f2d[576], perr[216], xesmcf[854], xpmap[928],
        xeslcf[550], xesucf[550], xercof[396], xf2cof[1976];
} Month;

/* A table of the file, first index running fastest, into one that counts from one. */
#define TABLE(to, n1, n2, n3, from)                \
    for (int k_ = 0; k_ < (n3); k_++)              \
        for (int j_ = 0; j_ < (n2); j_++)          \
            for (int i_ = 0; i_ < (n1); i_++) (to)[k_ + 1][j_ + 1][i_ + 1] = (from)[(k_ * (n2) + j_) * (n1) + i_]

/* Two maps, for a low and a high sunspot number, and a straight line between them. */
static void between(const float *two, int n, float low, float high, float div, float *to) {
    for (int i = 0; i < n; i++) to[i] = (two[i] * low + two[n + i] * high) / div;
}

/* REDMAP: one month's maps, brought to the sunspot number. */
static void redmap(const Month *m, int number, float spots) {
    static float map[464];
    ssn = spots;
    month = number;
    for (int j = 0; j < 6; j++)
        for (int i = 0; i < 10; i++) ikim[j + 1][i + 1] = m->ikim[j * 10 + i];
    TABLE(dud, 5, 12, 5, m->dud);
    for (int i = 0; i < 168; i++) fam[i / 14 + 1][i % 14 + 1] = m->fam[i];
    TABLE(sys, 9, 16, 6, m->sys);
    TABLE(f2d, 16, 6, 6, m->f2d);
    TABLE(perr, 9, 4, 6, m->perr);
    /* Six noise maps, then the land, then the ratio of height and thickness. */
    TABLE(p, 29, 16, 6, m->fakp);
    TABLE(p + 6, 29, 16, 1, m->fakmap);
    between(m->xpmap, 464, 125 - ssn, ssn - 25, 100, map);
    TABLE(p + 7, 29, 16, 1, map);
    for (int i = 0; i < 18; i++) abp[i / 2 + 1][i % 2 + 1] = i < 12 ? m->fakabp[i] : m->abmap[i - 12];
    memcpy(anew + 1, m->fone, 12);
    memcpy(bnew + 1, m->fone + 3, 12);
    memcpy(achi + 1, m->fone + 6, 8);
    memcpy(bchi + 1, m->fone + 8, 8);
    between(m->xeslcf, 275, 150 - ssn, ssn - 10, 140, cofion + 1);
    between(m->xesmcf, 427, 150 - ssn, ssn - 10, 140, cofion + 276);
    between(m->xesucf, 275, 150 - ssn, ssn - 10, 140, cofion + 703);
    between(m->xf2cof, 988, 100 - ssn, ssn, 100, cofion + 978);
    between(m->xfm3cf, 441, 100 - ssn, ssn, 100, cofion + 1966);
    between(m->xercof, 198, 150 - ssn, ssn - 10, 140, cofion + 2407);
}

/* ------------------------------------------------------------------------ height of reflection */

/* The search in a table of straight lines that GETHP uses both ways. */
static float lookup(float x, const float *xs, const float *ys) {
    for (int ih = 0; ih < 49; ih++) {
        float a = xs[ih], next = xs[ih + 1];
        if (a == next) {
            if (x == a) return ys[ih];
            continue;
        }
        if (a < next) {
            if (a - x <= 0 && !(x - next < 0)) continue;
        } else {
            if (a - x < 0) continue;
            if (x - next <= 0) continue;
        }
        return ys[ih] + (x - a) * (ys[ih + 1] - ys[ih]) / (next - a);
    }
    return ys[49];
}

/* GETHP: virtual and true height of reflection at a vertical frequency, by Gaussian integration through the electron density profile. */
static Heights gethp(float fxx) {
    const float *h = &htr[1][1], *f = &fnsq[1][1];
    float fr = fxx * fxx;
    if (fr - f[0] <= 0) return (Heights){h[0], h[0]};
    float ht = lookup(fr, f, h), virtual = 0;
    ht = ht - h[0];
    float hrmz = ht * twdiv * xnpl;
    for (int ig = 1; ig <= nt; ig++) {
        float side[2];
        for (int i = 0; i < 2; i++) {
            float zg = i ? 1 + xt[ig] : 1 - xt[ig];
            float zi = ht * (1 - twdiv * zg) + h[0];
            float ysq = zi - h[0] <= 0 ? f[0] : lookup(zi, h, f);
            ysq = MIN(ysq / fr, 0.9999f);
            side[i] = 1 / sqrtf(1 - ysq);
        }
        virtual = virtual + wt[ig] * (side[0] + side[1]);
    }
    return (Heights){h[0] + hrmz * virtual, h[0] + ht};
}

/* ------------------------------------------------------------------------ Shared parts: absorption, deciles, noise families, antenna gain */

/* XLIN: linear interpolation in column `k` of two tables. */
static float xlin(float x, float (*xn)[31], float (*yn)[31], int ntab, int k) {
    if (xn[k][1] - x > 0) return yn[k][1];
    for (int j = 1; j <= (ntab - 1); j++) {
        float a = xn[k][j];
        float bb = xn[k][j + 1];
        if (a == bb) {
            if (x == a) return yn[k][j];
            continue;
        } else if (a < bb) {
            if (a - x <= 0 && !(x - bb < 0)) continue;
        } else {
            if (a - x < 0) continue;
            if (x - bb <= 0) continue;
        }
        return yn[k][j] + (x - a) * (yn[k][j + 1] - yn[k][j]) / (bb - a);
    }
    return yn[k][ntab];
}

/* The polynomial approximation to the normal distribution's upper tail
 * that PRBMUF and FNORML share. */
static float normalTail(float ypx) {
    float yp = ypx;
    if (ypx < 0) yp = -ypx;
    yp = MIN(5.0f, yp);
    float qx = 1 + yp * (0.196854f + yp * (0.115194f + yp * (0.000344f + yp * 0.019527f)));
    qx = qx * qx * qx * qx;
    qx = 1 / qx;
    qx = 0.5f * qx;
    return qx;
}

/* FNORML: cumulative normal distribution. */
static float fnorml(float ypx) {
    float qx = normalTail(ypx);
    return ypx < 0 ? qx : 1 - qx;
}

/* PRBMUF: probability that the layer's MUF exceeds the operating frequency. */
static float prbmuf(float fmhz, float fgo, float fset, int il) {
    float z = fmhz - fgo;
    if (!(fset > 0)) return z <= 0 ? 1 : 0;
    float sig = z <= 0 ? fgo * sigl[il] / fset : fgo * sigu[il] / fset;
    sig = MAX(sig, 0.001f);
    z = z / sig;
    float qx = normalTail(z);
    return z < 0 ? 1 - qx : qx;
}

/* SELMOD: choose the sample area that controls the ray paths. */
static void selmod(void) {
    if (kfx == 1) {
        jmode = 1;
    } else if (kfx == 2) {
        jmode = fi[1][1] > fi[2][1] ? 2 : 1;
    } else {
        float delfi = fi[1][3] - fi[3][3];
        if (ABS(delfi) < 0.01f) {
            jmode = fi[1][1] > fi[3][1] ? 3 : 1;
        } else {
            jmode = delfi > 0 ? 3 : 1;
        }
    }
}

/* ANOIS1: 1 MHz atmospheric noise at the receiver for the two nearest time blocks. */
static void anois1(void) {
    cc = gmtr;
    kj = 6;
    if (cc - 22 < 0) kj = fint(cc / 4 + 1);
    tm = (float)(4 * kj - 2);
    if (cc - tm < 0) {
        jk = kj - 1;
    } else if (cc - tm == 0) {
        jk = kj;
    } else {
        jk = kj + 1;
    }
    if (jk <= 0) {
        jk = 6;
    } else if (jk - 6 > 0) {
        jk = 1;
    }
    float ceg = rlong < 0 ? 360 + rlong * r2d : rlongd;
    float xla = rlat * r2d;
    atnu = noisy(kj, xla, ceg);
    atny = noisy(jk, xla, ceg);
}

/* FOBBY: oblique frequencies (kHz) for each elevation angle of the reflectrix. */
static void fobby(int k) {
    for (int iaIndex = 1; iaIndex <= nang; iaIndex++) {
        float del = ang[iaIndex] * d2r;
        float rcosd = rz * cosf(del);
        for (int ih = 1; ih <= 30; ih++) {
            float fv = fvert[k][ih];
            float sphe = rcosd / (rz + htrue[k][ih]);
            float sqcos = 1 - sphe * sphe;
            sqcos = MAX(0.000001f, sqcos);
            float cphe = sqrtf(sqcos);
            float f = fv / cphe;
            freq = f;
            ifob[k][ih][iaIndex] = fint(1000 * f);
        }
    }
}

/* ALOSFV: deviative loss factor for the high-angle part of each layer. */
static void alosfv(int k) {
    float cf = alosfvCF;
    float hm1 = hpmuf[1] - htmuf[1];
    float hz = hi[k][1] - yi[k][1];
    for (int ih = 1; ih <= 10; ih++) {
        if (htrue[k][ih] - htmuf[1] <= 0) {
            afac[k][ih] = 0;
        } else {
            float zexp = -2 * (htrue[k][ih] - hz) / yi[k][1];
            zexp = MAX(zexp, -10);
            cf = 0.2f * expf(zexp);
            afac[k][ih] = cf * (hprim[k][ih] - htrue[k][ih] - hm1);
        }
    }
    alosfvCF = cf;
    if (fi[k][2] <= 0) {
        /* F2 layer with no F1 ledge; continuity at the E to F2 cusp. */
        float a2 = cf;
        hz = htrue[k][11];
        hm1 = hprim[k][13] - htrue[k][13];
        for (int ih = 11; ih <= 12; ih++) {
            float zexp = -2 * (htrue[k][ih] - hz) / yi[k][3];
            zexp = MAX(zexp, -10);
            cf = a2 * expf(zexp);
            cf = MAX(cf, 0.05f);
            afac[k][ih] = cf * (hprim[k][ih] - htrue[k][ih] - hm1);
        }
        afac[k][13] = 0;
        hm1 = hpmuf[3] - htmuf[3];
        for (int ih = 14; ih <= 30; ih++) {
            if (htrue[k][ih] - htmuf[3] <= 0) {
                afac[k][ih] = 0;
            } else {
                float zexp = -2 * (htrue[k][ih] - hz) / yi[k][3];
                zexp = MAX(zexp, -10);
                cf = 0.1f * expf(zexp);
                cf = MAX(cf, 0.5f);
                afac[k][ih] = cf * (hprim[k][ih] - htrue[k][ih] - hm1);
            }
        }
    } else {
        /* F1 layer; continuity at the E to F1 cusp. */
        float a2 = cf;
        hz = htrue[k][11];
        hm1 = hprim[k][13] - htrue[k][13];
        for (int ih = 11; ih <= 12; ih++) {
            float zexp = -2 * (htrue[k][ih] - hz) / yi[k][2];
            zexp = MAX(zexp, -10);
            cf = a2 * expf(zexp);
            cf = MAX(cf, 0.05f);
            afac[k][ih] = cf * (hprim[k][ih] - htrue[k][ih] - hm1);
        }
        afac[k][13] = 0;
        float htm = htmuf[2];
        float htp = hpmuf[2];
        hm1 = htp - htm;
        for (int ih = 14; ih <= 20; ih++) {
            if (htrue[k][ih] - htm <= 0) {
                afac[k][ih] = 0;
            } else {
                float zexp = -2 * (htrue[k][ih] - hz) / yi[k][2];
                zexp = MAX(zexp, -10);
                cf = 0.1f * expf(zexp);
                cf = MAX(cf, 0.05f);
                afac[k][ih] = cf * (hprim[k][ih] - htrue[k][ih] - hm1);
            }
        }
        /* F2 layer above the F1 ledge. */
        float a3 = cf;
        hz = htrue[k][21];
        hm1 = hprim[k][23] - htrue[k][23];
        for (int ih = 21; ih <= 22; ih++) {
            float zexp = -2 * (htrue[k][ih] - hz) / yi[k][3];
            zexp = MAX(zexp, -10);
            cf = a3 * expf(zexp);
            cf = MAX(0.05f, cf);
            afac[k][ih] = cf * (hprim[k][ih] - htrue[k][ih] - hm1);
        }
        afac[k][23] = 0;
        htm = htmuf[3];
        htp = hpmuf[3];
        hm1 = htp - htm;
        for (int ih = 24; ih <= 30; ih++) {
            if (htrue[k][ih] - htm <= 0) {
                afac[k][ih] = 0;
            } else {
                float zexp = -2 * (htrue[k][ih] - hz) / yi[k][3];
                zexp = MAX(zexp, -10);
                cf = 0.1f * expf(zexp);
                cf = MAX(cf, 0.05f);
                afac[k][ih] = cf * (hprim[k][ih] - htrue[k][ih] - hm1);
            }
        }
    }
    for (int ih = 1; ih <= 30; ih++) afac[k][ih] = MAX(0, afac[k][ih]);
}

static void copyArea(int source, int target) {
    clat[target] = clat[source];
    clong[target] = clong[source];
    glat[target] = glat[source];
    rd[target] = rd[source];
    gyz[target] = gyz[source];
    rat[target] = rat[source];
    gmdip[target] = gmdip[source];
    clck[target] = clck[source];
    abiy[target] = abiy[source];
    artic[target] = artic[source];
    sigpat[target] = sigpat[source];
    epspat[target] = epspat[source];
    hs[target] = hs[source];
    for (int il = 1; il <= 3; il++) {
        fs[target][il] = fs[source][il];
        fi[target][il] = fi[source][il];
        yi[target][il] = yi[source][il];
        hi[target][il] = hi[source][il];
    }
}

static void copyIonogram(int source, int target) {
    for (int il = 1; il <= 30; il++) {
        hprim[target][il] = hprim[source][il];
        htrue[target][il] = htrue[source][il];
        fvert[target][il] = fvert[source][il];
        afac[target][il] = afac[source][il];
        for (int iaIndex = 1; iaIndex <= 40; iaIndex++) {
            ifob[target][il][iaIndex] = ifob[source][il][iaIndex];
        }
    }
}

/* SETLNG: for short paths, copy the sample areas so every slot is filled. */
static void setlng(void) {
    if (kfx >= 3) return;
    if (kfx <= 1) {
        for (int target = 2; target <= 5; target++) copyArea(1, target);
        for (int target = 2; target <= 3; target++) copyIonogram(1, target);
    } else {
        for (int target = 4; target <= 5; target++) copyArea(3, target);
        copyIonogram(2, 3);
    }
}

/* SYSSY: excess system loss, its deciles and prediction errors from the tables. */
static SystemLoss syssy(float g, float pt, int nn) {
    int j = fint(pt + 0.5f);
    float gg = ABS(g) * 5.729577e1f;
    int kjIndex = fint(((gg - 40) / 5) + 1.5f);
    if (kjIndex <= 0) {
        kjIndex = 1;
    } else if (kjIndex - 9 > 0) {
        kjIndex = 9;
    }
    int kk = g >= 0 ? 0 : 8;
    int nd = g >= 0 ? 0 : 3;
    int lj = fint((float)j / 3 + 0.67f);
    if (lj - 1 < 0) lj = 8;
    int lol = lj + kk;
    int ld = fint((float)j / 6 + 0.67f);
    if (ld - 1 < 0) ld = 4;
    float fm = sys[nn][lol][kjIndex];
    float duValue = sys[nn + 1][lol][kjIndex];
    float dlValue = sys[nn - 1][lol][kjIndex];
    return (SystemLoss){fm, duValue / 1.28f, dlValue / 1.28f, perr[nd + 1][ld][kjIndex], perr[nd + 2][ld][kjIndex], perr[nd + 3][ld][kjIndex]};
}

/* SIGDIS: absorption parameters and the signal distribution for this path. */
static void sigdis(void) {
    float glav = 0;
    int kfxx = kfx;
    float xkf = (float)kfxx;
    float xadj = 0, xsu = 0, xsl = 0, xfmp = 0, xsup = 0, xslp = 0;
    float ac = 0;
    feav = 0;
    for (int kk = 1; kk <= kfxx; kk++) {
        abiy[kk] = -0.04f + expf(-2.937f + 0.8445f * fi[kk][1]);
        abiy[kk] = MAX(0.1f, abiy[kk]);
        int idp = gcdkm > 2500 ? 5 : 2;
        SystemLoss loss = syssy(glat[kk], clck[kk], idp);
        adj = loss.fm;
        xadj = xadj + loss.fm;
        xsu = xsu + loss.su;
        xsl = xsl + loss.sl;
        xfmp = xfmp + loss.fmp;
        xsup = xsup + loss.sup;
        xslp = xslp + loss.slp;
        feav = feav + fi[kk][1];
        ac = ac + abiy[kk];
        artic[kk] = adj;
        glav = glav + ABS(glat[kk]);
    }
    glav = glav / xkf;
    aglat = glav;
    acav = ac / xkf;
    feav = feav / xkf;
    adj = xadj / xkf;
    su = xsu / xkf;
    sl = xsl / xkf;
    ads = xfmp / xkf;
    sus = xsup / xkf;
    sls = xslp / xkf;
    int k = jmode;
    htloss = 88;
    xve = xlin(90, htrue, fvert, 30, k);
    xve = xve / fi[k][1];
    xnuz = 63.07f;
    hnu = 4.39f;
    if (feav - 2.0f > 0) {
        afe = 1.359f;
        bfe = 8.617f;
    } else if (feav - 0.5f <= 0) {
        afe = 0;
        bfe = 0;
    } else {
        afe = 1.359f * (feav - 0.5f) / 1.5f;
        bfe = 8.617f * (feav - 0.5f) / 1.5f;
    }
    /* The tables are for the frequency FTAB. */
    glav = glav * r2d;
    float ftab;
    if (glav - 40 <= 0) {
        ftab = yfot[3];
    } else if (glav - 50 <= 0) {
        ftab = yfot[3];
        ftab = ftab - (glav - 40) * (ftab - 10) / 10;
    } else {
        ftab = 10;
    }
    float eslsm = 0;
    if (ymuf[4] > 0) {
        float pes0 = prbmuf(ftab, ymuf[4], ymuf[4], 4);
        pes0 = MAX(0.1f, pes0);
        pes0 = MIN(0.9f, pes0);
        eslsm = -10 * log10f(1 - pes0);
    }
    float pf2 = prbmuf(ftab, ymuf[3], ymuf[3], 3);
    pf2 = MAX(0.1f, pf2);
    float f2lsm = -10 * log10f(pf2);
    asm_ = adj - eslsm - f2lsm;
    asm_ = MAX(asm_, 0);
    /* Upper decile. */
    float pes = 0;
    if (yfot[4] > 0) {
        pes = prbmuf(ftab, yfot[4], yfot[4], 4);
        pes = MAX(0.1f, pes);
        pes = MIN(0.9f, pes);
    }
    pf2 = prbmuf(ftab, yhpf[3], yhpf[3], 3);
    pf2 = MAX(0.1f, pf2);
    dsu = 1.28f * sl - (10 * log10f(1 - pes) + eslsm) - (10 * log10f(pf2) + f2lsm);
    dsu = MAX(dsu, 0.5f);
    /* Lower decile. */
    pes = 0;
    if (yhpf[4] > 0) {
        pes = prbmuf(ftab, yhpf[4], yhpf[4], 4);
        pes = MAX(0.1f, pes);
        pes = MIN(0.9f, pes);
    }
    pf2 = prbmuf(ftab, yfot[3], yfot[3], 3);
    pf2 = MAX(0.1f, pf2);
    dsl = 1.28f * su - (-10 * log10f(1 - pes) - eslsm) - (-10 * log10f(pf2) - f2lsm);
    dsl = MAX(1, dsl);
}

/* GENFAM: frequency dependence of atmospheric noise, with its deciles
 * and prediction errors. */
static NoiseFamily genfam(float y2, int iblk, float freq, float z) {
    int ibk = iblk;
    if (y2 < 0) ibk = ibk + 6;
    float u1 = -0.75f;
    float x = log10f(freq);
    float u = (8 * powf(2, x) - 11) / 4;
    float pz = 0, px = 0, cz = 0;
    for (int pass = 1; pass <= 2; pass++) {
        pz = u1 * fam[ibk][1] + fam[ibk][2];
        px = u1 * fam[ibk][8] + fam[ibk][9];
        for (int i = 3; i <= 7; i++) {
            pz = u1 * pz + fam[ibk][i];
            px = u1 * px + fam[ibk][i + 7];
        }
        if (pass == 1) {
            cz = z * pz + px;
            cz = z + z - cz;
            u1 = u;
        }
    }
    float fa = cz * pz + px;
    if (freq > 20) x = log10f(20);
    float v[6] = {0};
    for (int i = 1; i <= 5; i++) {
        if (i == 5 && freq > 10) x = 1;
        float y = dud[i][ibk][1];
        for (int j = 2; j <= 5; j++) y = y * x + dud[i][ibk][j];
        v[i] = y;
    }
    return (NoiseFamily){fa, v[1], v[2], v[5], v[3], v[4]};
}

/* GAIN for an antenna (`itr` 1 transmitter, 2 receiver): gain in dBi at
 * elevation `delta` radians, and the antenna efficiency. */
static Gain gain(int itr, float delta, float fmc) {
    const Antenna *antenna = itr == 1 ? txAntenna : rxAntenna;
    if (!(antenna->low <= fmc && fmc <= antenna->high)) return (Gain){0, 0};
    int i = fint(fmc);
    int ip1 = i + 1;
    ip1 = MIN(30, ip1);
    float xfmc = fmc - (float)i;
    float deltd = delta * r2d;
    int j = fint(deltd + 1);
    j = MIN(j, 91);
    int jp1 = j + 1;
    jp1 = MIN(91, jp1);
    float xdelta = deltd - (float)(j - 1);
    float xx = antenna->gain[j][i];
    float yx = antenna->gain[j][ip1];
    float xy = antenna->gain[jp1][i];
    float yy = antenna->gain[jp1][ip1];
    float rx = xx + xfmc * (yx - xx);
    float ry = xy + xfmc * (yy - xy);
    float rain = rx + xdelta * (ry - rx);
    float effValue = antenna->loss[i] + xfmc * (antenna->loss[ip1] - antenna->loss[i]);
    return (Gain){rain, effValue};
}

/* GAIN with a negative first argument: ground reflection loss at sample area `ig`. */
static float groundLoss(int ig, float delta, float fmc) {
    float sigma = sigpat[ig];
    float er = epspat[ig];
    if (sigma <= 0) return 0;
    float x = 18000 * sigma / fmc;
    float t = cosf(delta);
    float q = sinf(delta);
    float r = q * q;
    float s = r * r;
    float ert = er - t * t;
    float rho = sqrtf(ert * ert + x * x);
    float rho12 = sqrtf(rho);
    float alpha = -atanf(x / ert);
    float u = er * er + x * x;
    float v = sqrtf(u);
    float asxv = asinf(x / v);
    float cv = sqrtf(rho * rho + u * u * s - 2 * rho * u * r * cosf(alpha + 2 * asxv)) / (rho + u * r + 2 * rho12 * v * q * cosf(alpha * 0.5f + asxv));
    float ch = sqrtf(rho * rho + s - 2 * rho * r * cosf(alpha)) / (rho + r + 2 * rho12 * q * cosf(alpha * 0.5f));
    float rain = 4.3429f * logf(0.5f * (ch * ch + cv * cv));
    rain = ABS(rain);
    if (delta <= 0.00000001f) rain = 6;
    return rain;
}

/* PWRDB: transmitter power in dBW at a frequency. */
static float pwrdb(float freq) {
    float f = freq;
    if (f < 2) f = 2;
    if (f > 30) f = 30;
    if (txAntenna->low <= f && f <= txAntenna->high) return pwrdba;
    return 30;
}

/* ALLMODES: reset (flag 0) or append the current hop's modes to the
 * list for this frequency. */
static void allmodes(int iflg) {
    int ist = 1;
    int lst = 6;
    if (iflg == 0) {
        nmmod = 0;
        for (int i = 1; i <= 20; i++) {
            ztloss[i] = 99999;
            ztllow[i] = 999;
            ztlhgh[i] = 999;
            zhp[i] = -1;
        }
        return;
    } else if (iflg == 1) {
        ist = 1;
        hp[2] = hp[1];
        ztloss[2] = 32000;
        lst = 1;
        iznmode[nmmod + 2] = nmode[2];
        zb[nmmod + 2] = b[2];
    } else if (iflg == 2) {
        ist = 4;
        lst = 5;
    }
    for (int i = ist; i <= lst; i++)
        if (hp[i] > 0) {
            nmmod = nmmod + 1;
            ztloss[nmmod] = tloss[i];
            ztllow[nmmod] = tllow[i];
            ztlhgh[nmmod] = tlhgh[i];
            zhp[nmmod] = hp[i];
            zcrel[nmmod] = crel[i];
            zrely[nmmod] = rely[i];
            zhn[nmmod] = hn[i];
            iznmode[nmmod] = nmode[i];
            zsn[nmmod] = sn[i];
            zfldst[nmmod] = fldst[i];
            zsigpow[nmmod] = sigpow[i];
            zb[nmmod] = b[i];
            ztimed[nmmod] = timed[i];
            zabps[nmmod] = abps[i];
            zprob[nmmod] = prob[i];
            zrgain[nmmod] = rgain[i];
            ztgain[nmmod] = tgain[i];
            zfslos[nmmod] = fslos[i];
            zspro[nmmod] = spro[i];
            zeff[nmmod] = eff[i];
            zgrlos[nmmod] = grlos[i];
            zadv[nmmod] = adv[i];
            zobf[nmmod] = obf[i];
        }
}

/* ------------------------------------------------------------------------ Path geometry and the ionosphere along the path */

/* GEOM: great-circle distance, bearings and the sample areas along the path. */
static void geom(void) {
    float epslon = 1.0e-7f;
    float ddx = 0.03f;
    float glt = gMagneticLat * d2r;
    float glg = gMagneticLon * d2r;
    if (ABS(tlatd - rlatd) <= ddx && ABS(tlongd - rlongd) <= ddx) {
        /* Move the receiver away from the transmitter a little. */
        float dd = ddx;
        if (rlatd < 0) dd = -ddx;
        rlatd = tlatd - dd;
    }
    tlat = tlatd * d2r;
    tlong = tlongd * d2r;
    rlat = rlatd * d2r;
    rlong = rlongd * d2r;
    if (ABS(rlatd) > 89.9f) rlong = 0;
    if (ABS(tlatd) > 89.9f) tlong = 0;
    dlong = tlong - rlong;
    if (ABS(dlong) > pi) dlong = dlong - fsign(pi2, dlong);
    if (npsl == 1) dlong = dlong - fsign(pi2, dlong);
    float qcos = sinf(tlat) * sinf(rlat) + cosf(tlat) * cosf(rlat) * cosf(dlong);
    if (ABS(qcos) > 1) qcos = fsign(1, qcos);
    gcd = acosf(qcos);
    if (gcd < 0.000001f) gcd = 0.000001f;
    if (npsl == 1) gcd = pi2 - gcd;
    gcdkm = gcd * rz;
    if (cosf(tlat) - epslon <= 0) {
        btr = tlat <= 0 ? 0 : pi;
    } else {
        qcos = (sinf(rlat) - sinf(tlat) * cosf(gcd)) / (cosf(tlat) * sinf(gcd));
        if (ABS(qcos) > 1) qcos = fsign(1, qcos);
        btr = acosf(qcos);
    }
    if (dlong > 0) btr = pi2 - btr;
    float brt;
    if (cosf(rlat) - epslon <= 0) {
        brt = rlat <= 0 ? 0 : pi;
    } else {
        qcos = (sinf(tlat) - sinf(rlat) * cosf(gcd)) / (cosf(rlat) * sinf(gcd));
        if (ABS(qcos) > 1) qcos = fsign(1, qcos);
        brt = acosf(qcos);
    }
    if (dlong < 0) brt = pi2 - brt;
    btrd = btr * r2d;
    brtd = brt * r2d;
    /* Sample areas. */
    if (gcdkm <= 2000.01f) {
        km = 1;
        rd[1] = gcd / 2;
    } else if (gcdkm <= 4000) {
        km = 3;
        rd[1] = 1000 / rz;
        rd[2] = gcd / 2;
        rd[3] = gcd - rd[1];
    } else {
        km = 5;
        rd[1] = 1000 / rz;
        rd[2] = rd[1] + rd[1];
        rd[3] = gcd / 2;
        rd[4] = gcd - rd[2];
        rd[5] = gcd - rd[1];
    }
    for (int i = 1; i <= km; i++) {
        float drf = rd[i];
        float ctlat = cosf(tlat);
        float rflt;
        float rflg;
        if (ctlat - epslon < 0) {
            rflt = tlat - fsign(drf, tlat);
            if (ABS(rflt) > pio2) rflt = pio2 * fsign(1, rflt);
            rflg = rlong;
        } else {
            qcos = cosf(drf) * sinf(tlat) + sinf(drf) * cosf(tlat) * cosf(btr);
            if (ABS(qcos) > 1) qcos = fsign(1, qcos);
            rflt = pio2 - acosf(qcos);
            if (cosf(rflt) - epslon <= 0) {
                rflg = tlong;
            } else {
                qcos = (cosf(drf) - sinf(rflt) * sinf(tlat)) / (cosf(rflt) * cosf(tlat));
                if (ABS(qcos) > 1) qcos = fsign(1, qcos);
                rflg = acosf(qcos);
                if (drf >= pi) rflg = pi2 - rflg;
                rflg = tlong - fsign(rflg, dlong);
                if (ABS(rflg) > pi) rflg = rflg - fsign(pi2, rflg);
            }
        }
        qcos = sinf(glt) * sinf(rflt) + cosf(glt) * cosf(rflt) * cosf(rflg - glg);
        if (ABS(qcos) > 1) qcos = fsign(1, qcos);
        float gat = acosf(qcos);
        glat[i] = pio2 - gat;
        clat[i] = rflt;
        clong[i] = rflg;
        float clg = magvar(rflt, rflg, i);
        float rfltd = rflt * r2d;
        float clgd = clg * r2d;
        if (clgd < 0) clgd = clgd + 360;
        float wld = noisy(7, rfltd, clgd);
        if (wld >= 0) {
            sigpat[i] = 0.001f;
            epspat[i] = 4;
        } else {
            sigpat[i] = 5;
            epspat[i] = 80;
        }
    }
    alatd = ABS(clat[1]) * r2d;
    if (km != 1) alatd = ABS((clat[1] + clat[2] + clat[3]) / 3.0f) * r2d;
}

/* MAGVAR: gyrofrequency and modified magnetic dip at a sample area.
 * Returns the east longitude. */
static float magvar(float cenlat, float cenlg, int ii) {
    float c360 = 360 * d2r;
    float clg = cenlg < 0 ? c360 + cenlg : cenlg;
    Field une = magfin(cenlat, clg, 300000);
    float hhm = sqrtf(une.up * une.up + une.north * une.north + une.east * une.east);
    gyz[ii] = 2.8f * hhm;
    float tmp = une.north * une.north + une.east * une.east;
    float gob = cosf(cenlat);
    if (gob <= 0.000001f) gob = 0.000001f;
    gmdip[ii] = atanf(atanf(-une.up / sqrtf(tmp)) / sqrtf(gob));
    return clg;
}

static const float magCT[] = {0.0f, 0.0f, 0.33333333f, 0.26666667f, 0.25714286f, 0.25396825f, 0.25252525f, 0, 0, 0, 0.2f, 0.22857142f, 0.23809523f, 0.24242424f, 0, 0, 0, 0, 0.14285714f, 0.19047619f, 0.21212121f, 0, 0, 0, 0, 0, 0.11111111f, 0.16161616f, 0, 0, 0, 0, 0, 0, 0.09090909f, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
static const float magG[] = {0.0f, 0.304112f, 0.024035f, -0.031518f, -0.041794f, 0.016256f, -0.019523f, 0, 0.021474f, -0.051253f, 0.062130f, -0.045298f, -0.034407f, -0.004853f, 0, 0, -0.013381f, -0.024898f, -0.021795f, -0.019447f, 0.003212f, 0, 0, 0, -0.006496f, 0.007008f, -0.000608f, 0.021413f, 0, 0, 0, 0, -0.002044f, 0.002775f, 0.001051f, 0, 0, 0, 0, 0, 0.000697f, 0.000227f, 0, 0, 0, 0, 0, 0, 0.001115f};
static const float magH[] = {0, 0, 0, 0, 0, 0, 0, 0, -0.057989f, 0.033124f, 0.014870f, -0.011825f, -0.000796f, -0.005758f, 0, 0, -0.001579f, -0.004075f, 0.010006f, -0.002f, -0.008735f, 0, 0, 0, 0.00021f, 0.00043f, 0.004597f, -0.003406f, 0, 0, 0, 0, 0.001385f, 0.002421f, -0.000118f, 0, 0, 0, 0, 0, -0.001218f, -0.001116f, 0, 0, 0, 0, 0, 0, -0.000325f};

/* MAGFIN: the magnetic field vector (up, north, east) from the 1960 Jensen and Cain model. */
static Field magfin(float lat, float lon, float height) {
    float pp[8][8] = {{0}};
    float dp[8][8] = {{0}};
    pp[1][1] = 1;
    float cp[8] = {0};
    float sp[8] = {0};
    float aor[8] = {0};
    cp[1] = 1;

    float rdLimit = 1.56905124f;
    float hc = 6371200;
    float p2 = lon;
    float p1 = lat;
    if (p1 > rdLimit) {
        p1 = rdLimit;
        p2 = 0;
    } else if (p1 < -rdLimit) {
        p1 = -rdLimit;
        p2 = 0;
    }
    float phi = p2;
    float ar = hc / (hc + height);
    float c = sinf(p1);
    float s = sqrtf(cp[1] - c * c);
    sp[2] = sinf(phi);
    cp[2] = cosf(phi);
    aor[1] = ar * ar;
    aor[2] = aor[1] * ar;
    for (int m = 3; m <= 7; m++) {
        sp[m] = sp[2] * cp[m - 1] + cp[2] * sp[m - 1];
        cp[m] = cp[2] * cp[m - 1] - sp[2] * sp[m - 1];
        aor[m] = ar * aor[m - 1];
    }
    float bv = 0, bn = 0, bphi = 0;
    for (int n = 2; n <= 7; n++) {
        float fn = (float)n;
        float sumr = 0, sumt = 0, sump = 0;
        for (int m = 1; m <= n; m++) {
            if (n == m) {
                pp[n][n] = s * pp[n - 1][n - 1];
                dp[n][n] = s * dp[n - 1][n - 1] + c * pp[n - 1][n - 1];
            } else if (n == 2) {
                pp[1][2] = c;
                dp[1][2] = -s;
            } else {
                pp[m][n] = c * pp[m][n - 1] - magCT[(m - 1) * 7 + n - 1] * pp[m][n - 2];
                dp[m][n] = c * dp[m][n - 1] - s * pp[m][n - 1] - magCT[(m - 1) * 7 + n - 1] * dp[m][n - 2];
            }
            float fm = (float)(m - 1);
            float ts = magG[(m - 1) * 7 + n - 1] * cp[m] + magH[(m - 1) * 7 + n - 1] * sp[m];
            sumr = sumr + pp[m][n] * ts;
            sumt = sumt + dp[m][n] * ts;
            sump = sump + fm * pp[m][n] * (-magG[(m - 1) * 7 + n - 1] * sp[m] + magH[(m - 1) * 7 + n - 1] * cp[m]);
        }
        bv = bv + aor[n] * fn * sumr;
        bn = bn - aor[n] * sumt;
        bphi = bphi - aor[n] * sump;
    }
    return (Field){-bv, bn, -bphi / s};
}

/* NOISY: evaluate one of the two-variable Fourier maps (1-6 atmospheric
 * noise, 7 land mass, 8 F2 height-to-semithickness ratio). */
static float noisy(int kj, float xla, float ceg) {
    float alf = abp[kj][1];
    float bet = abp[kj][2];
    int lm = kj == 8 ? 15 : 29;
    int ln = kj == 8 ? 10 : 15;
    float sx[16] = {0};
    float zz[30] = {0};
    float q = 0.0087266466f * ceg;
    float c1 = cosf(q);
    float s1 = sinf(q);
    sx[1] = s1;
    float cx = c1;
    for (int k = 2; k <= ln; k++) {
        float tx = sx[k - 1];
        sx[k] = tx * c1 + cx * s1;
        cx = cx * c1 - tx * s1;
    }
    for (int j = 1; j <= lm; j++) {
        float rj = 0;
        for (int k = 1; k <= ln; k++) rj = rj + sx[k] * p[kj][k][j];
        zz[j] = rj + p[kj][16][j];
    }
    q = 0.01745329252f * (xla + 90);
    s1 = sinf(q);
    c1 = cosf(q);
    sx[1] = s1;
    cx = c1;
    float r = 0;
    for (int k = 1; k <= lm; k++) {
        r = r + sx[1] * zz[k];
        float ss = sx[1] * c1 + cx * s1;
        cx = cx * c1 - sx[1] * s1;
        sx[1] = ss;
    }
    return r + alf + bet * q;
}

/* CNGTIM: convert between universal and local mean time at a longitude. */
static void cngtim(float *time, float xtheta, int isw) {
    if (xtheta == 0) return;
    float theta = xtheta < 0 ? 360 + xtheta : xtheta;
    float fint1 = (float)fint(theta / 180);
    float fint2 = (float)fint(theta / 360);
    *time = *time + (float)isw * (theta / 15.0f - fint1 * 24 + fint2 * 24);
    if (*time < 0) *time = *time + 24;
    *time = *time - fint2 * 24;
    while (true) {
        if (*time < 0) {
            *time = *time + 24;
        } else if (*time - 24 > 0) {
            *time = *time - 24;
        } else {
            break;
        }
    }
}

/* GEOTIM: local times at the terminals and sample areas for a UT hour. */
static void geotim(float jt) {
    float ckc = jt;
    gmt = ckc;
    cngtim(&ckc, tlong * r2d, 1);
    float temp = ckc;
    it = fint(gmt);
    if (it <= 0) it = 24;
    utime[it] = gmt;
    xlmt[it] = temp;
    ckc = gmt;
    cngtim(&ckc, rlong * r2d, 1);
    gmtr = ckc;
    for (int ii = 1; ii <= km; ii++) {
        ckc = gmt;
        cngtim(&ckc, clong[ii] * r2d, 1);
        clck[ii] = ckc;
    }
}

/* SANG: limit the elevation-angle scan by path length. */
static void sang(void) {
    static const int nangx[] = {40, 34, 29, 24, 19, 14, 12, 9};
    int id = fint(gcdkm / 2000 + 1);
    id = MIN(id, 8);
    int iang = nangx[id - 1];
    if (amind > 0 && ang[iang] - 10 - amind < 0) {
        for (int iaIndex = 1; iaIndex <= 40; iaIndex++) {
            iang = iaIndex;
            if (ang[iang] - 8.5f - amind >= 0) break;
        }
    }
    nang = iang;
}

/* VIRTIM: collapse the coefficient maps to the current universal time. */
static void virtim(void) {
    float c[9] = {0};
    float s[9] = {0};
    float time = (15 * gmt - 180) * d2r;
    c[1] = cosf(time);
    s[1] = sinf(time);
    for (int jb = 2; jb <= 8; jb++) {
        c[jb] = c[1] * c[jb - 1] - s[1] * s[jb - 1];
        s[jb] = c[1] * s[jb - 1] + s[1] * c[jb - 1];
    }
    for (int iz = 1; iz <= 6; iz++) {
        int j = ikim[iz][10];
        int i = ikim[iz][9] + 1;
        for (int jb = 1; jb <= i; jb++) {
            int isubb = ia[iz] + (jb - 1) * ib[iz];
            int isuba = icab[iz] + jb - 1;
            ab[isuba] = cofion[isubb];
            if (j >= 1) {
                for (int ka = 1; ka <= j; ka++) {
                    int isubc = isubb + 2 * ka - 1;
                    ab[isuba] = ab[isuba] + s[ka] * cofion[isubc] + c[ka] * cofion[isubc + 1];
                }
            }
        }
    }
}

/* TIMVAR: solar zenith angle, E and F1 layers, and the F2 height ratio. */
static void timvar(void) {
    float ssl = (180 - 15 * gmt) * d2r;
    for (int ii = 1; ii <= km; ii++) {
        float cenlg = clong[ii];
        float cenlat = clat[ii];
        float cendog = ABS(cenlat - d2r * sunLat(1, month));
        float ssp = sunLat(2, month) * d2r;
        float cencat = ABS(cenlat - ssp);
        if (cendog - cencat > 0) ssp = sunLat(1, month) * d2r;
        float clock = gmt + cenlg / 0.261799387f;
        if (24 - clock < 0) {
            clock = clock - 24;
        } else if (clock <= 0) {
            clock = clock + 24;
        }
        clck[ii] = clock;
        float z = cenlg - ssl;
        float cycen = sinf(cenlat) * sinf(ssp) + cosf(cenlat) * cosf(ssp) * cosf(z);
        cycen = acosf(cycen);
        ef1var(ABS(cycen), ii);
        float gm = ABS(glat[ii]) * r2d - 45;
        z = cycen * r2d;
        if (clock - 12.0f < 0) z = -z;
        z = z + 180.0f;
        float ym = noisy(8, gm, z);
        if (ym - 2.0f < 0) ym = 2.0f;
        rat[ii] = ym;
        abiy[ii] = -0.04f + expf(-2.937f + 0.8445f * fi[ii][1]);
    }
}

/* EF1VAR: E and F1 layer critical frequency, height and semithickness. */
static void ef1var(float cycen, int ii) {
    float betae = 5.5f, betaf1 = 4.0f;
    versy(6, 6, ii);
    if (gamma_[6] - 0.36f < 0) gamma_[6] = 0.36f * sqrtf(1 + 0.0098f * ssn);
    fi[ii][1] = gamma_[6] * psc[1];
    hi[ii][1] = 110;
    yi[ii][1] = hi[ii][1] / betae;
    float z = cycen * r2d;
    float cosz = cosf(cycen);
    float cosdi = cosf(gmdip[ii]);
    float zmax = achi[1] + bchi[1] * ssn + (achi[2] + bchi[2] * ssn) * cosdi;
    zenmax[ii] = zmax;
    zenang[ii] = z;
    if (z <= zmax) {
        fi[ii][2] = (anew[1] + bnew[1] * ssn) + (anew[2] + bnew[2] * ssn) * cosz + (anew[3] + bnew[3] * ssn) * cosz * cosz;
        fi[ii][2] = fi[ii][2] * psc[2];
        hi[ii][2] = 165 + 0.6428f * z;
        yi[ii][2] = hi[ii][2] / betaf1;
    } else {
        fi[ii][2] = 0;
        hi[ii][2] = 0;
        yi[ii][2] = 0;
    }
}

/* VERSY: evaluate maps `kik` through `lik` at a sample area
 * (1-3 sporadic E, 4 foF2, 5 M(3000)F2, 6 foE). */
static void versy(int kik, int lik, int ii) {
    double g[80] = {0};
    float c360 = 360 * d2r;
    float cenlg = clong[ii];
    float cenlat = clat[ii];
    float clg = cenlg < 0 ? c360 + cenlg : cenlg;
    float gob = cosf(cenlat);
    for (int iz = kik; iz <= lik; iz++) {
        double x = (double)(iz != 6 ? gmdip[ii] : cenlat);
        float y = clg;
        int i = ikim[iz][9] + 1;
        int k = ikim[iz][1];
        double sx = sin(x);
        g[1] = 1;
        g[2] = sx;
        if (k >= 2) {
            for (int ka = 2; ka <= k; ka++) g[ka + 1] = sx * g[ka];
        }
        int kdif = ikim[iz][2] - k;
        if (kdif != 0) {
            int jg = 1;
            double cx = (double)(gob);
            double t = (double)(y);
            while (true) {
                int kk = ikim[iz][jg] + 4;
                g[kk - 2] = cx * cos(t);
                g[kk - 1] = cx * sin(t);
                int lo = ikim[iz][jg + 1];
                if (kdif != 2 && lo >= kk) {
                    int ka = kk;
                    while (ka <= lo) {
                        g[ka] = sx * g[ka - 2];
                        g[ka + 1] = sx * g[ka - 1];
                        ka += 2;
                    }
                }
                if (jg == 8) break;
                kdif = ikim[iz][jg + 2] - lo;
                if (kdif == 0) break;
                cx = cx * (double)(gob);
                jg = jg + 1;
                t = (double)((float)jg * y);
            }
        }
        float value = (float)(g[1] * (double)(ab[icab[iz]]));
        if (i >= 2) {
            for (int jb = 2; jb <= i; jb++) value = (float)((double)(value) + (double)(ab[icab[iz] + jb - 1]) * g[jb]);
        }
        gamma_[iz] = value;
    }
}

/* F2VAR: F2 layer critical frequency, height and semithickness. */
static void f2var(void) {
    float xf1 = 1.1f, delz = 2;
    for (int ii = 1; ii <= km; ii++) {
        versy(4, 5, ii);
        f2m3[ii] = gamma_[5];
        hpf2[ii] = 1490 / gamma_[5] - 176;
        fi[ii][3] = (gamma_[4] + 0.5f * gyz[ii]) * psc[3];
        float zmax = zenmax[ii];
        float z = zenang[ii];
        fi[ii][2] = MIN(fi[ii][2], fi[ii][3] - 0.2f);
        float fc = 0.834f * fi[ii][3];
        float ec = fi[ii][1];
        float fcec = fc / ec;
        fcec = MAX(fcec, 1.1f);
        float ret = fcec * logf((fcec + 1) / (fcec - 1));
        ret = (ret - 2) * yi[ii][1];
        float fc1 = fi[ii][2];
        if (fc1 > 0) {
            float ffec = fc / fc1;
            float rft;
            if (zmax - delz - z >= 0) {
                ffec = MAX(ffec, xf1);
                rft = ffec * logf((ffec + 1) / (ffec - 1));
                rft = 0.5f * yi[ii][2] * (rft - 2);
            } else {
                /* Near the day-night line: lift F1 into F2 and fade its retardation. */
                ffec = MAX(ffec, xf1);
                float zn = zmax - delz;
                float hn = 165 + 0.6428f * zn;
                float yn = hn * (yi[ii][2] / hi[ii][2]);
                float rfn = ffec * logf((ffec + 1) / (ffec - 1));
                rfn = 0.5f * yn * (rfn - 2);
                float sz = (z - zn) / delz;
                rft = rfn * (1 - sz);
                float hm = hpf2[ii] - ret;
                float ym = hm / rat[ii];
                float dhn = (hm - ym) - (hn - yn);
                if (dhn > 0) {
                    float dh = dhn * (1 - sz);
                    hi[ii][2] = (hm - ym) - dh + yi[ii][2];
                    if (fc1 - fc > 0) {
                        float y1max = yn + (ym - yn) * (fc1 / fi[ii][3] - 0.834f) / 0.166f;
                        yi[ii][2] = yn + (y1max - yn) * sz;
                        hi[ii][2] = (hm - ym) - dh + yi[ii][2];
                    }
                }
            }
            ret = ret + rft;
        }
        hi[ii][3] = hpf2[ii] - ret;
        yi[ii][3] = hi[ii][3] / rat[ii];
    }
}

/* ESIND: sporadic E critical frequencies (lower decile, median, upper decile). */
static void esind(void) {
    for (int ii = 1; ii <= km; ii++) {
        hs[ii] = 110;
        versy(1, 3, ii);
        fs[ii][1] = gamma_[3] * psc[4];
        fs[ii][2] = gamma_[2] * psc[4];
        fs[ii][3] = gamma_[1] * psc[4];
    }
}

/* IONSET: move each layer's parameters into the control-point slots and
 * make the layers consistent with one another. */
static void ionset(void) {
    if (km <= 1) {
        kfx = 1;
    } else if (km <= 3) {
        kfx = 2;
        fi[1][3] = fi[2][3];
        yi[1][3] = yi[2][3];
        hi[1][3] = hi[2][3];
        fi[2][1] = fi[3][1];
        yi[2][1] = yi[3][1];
        hi[2][1] = hi[3][1];
        fi[2][2] = fi[3][2];
        yi[2][2] = yi[3][2];
        hi[2][2] = hi[3][2];
    } else {
        kfx = 3;
        fi[1][3] = fi[2][3];
        yi[1][3] = yi[2][3];
        hi[1][3] = hi[2][3];
        for (int i = 1; i <= 3; i++) {
            fi[2][i] = fi[3][i];
            yi[2][i] = yi[3][i];
            hi[2][i] = hi[3][i];
        }
        fi[3][1] = fi[5][1];
        yi[3][1] = yi[5][1];
        hi[3][1] = hi[5][1];
        fi[3][2] = fi[5][2];
        yi[3][2] = yi[5][2];
        hi[3][2] = hi[5][2];
        fi[3][3] = fi[4][3];
        yi[3][3] = yi[4][3];
        hi[3][3] = hi[4][3];
    }
    for (int k = 1; k <= kfx; k++) {
        if (fi[k][2] > 0) {
            if (fi[k][2] - fi[k][1] - 0.2f <= 0 || fi[k][3] - fi[k][2] - 0.2f <= 0) {
                fi[k][2] = 0;
                yi[k][2] = 0;
                hi[k][2] = 0;
            } else {
                hi[k][2] = MIN(hi[k][2], hi[k][3]);
            }
        }
        float hdif = hi[k][3] - hi[k][1] - 2;
        yi[k][3] = MIN(yi[k][3], hdif);
    }
}

/* ------------------------------------------------------------------------ Electron density, virtual heights and the MUF of the circuit */

/* LECDEN: build the electron density profile for control point `k`. */
static void lecden(int k) {
    float xlow = 0.8516f;
    float hz = hi[k][1] - yi[k][1];
    float xup = 0.98f * fi[k][1] / fi[k][3];
    float hlow = hz + yi[k][1] * (1 + sqrtf(1 - xlow * xlow));
    float hte = hi[k][1] + yi[k][1];
    float hb2 = hi[k][3] - yi[k][3];
    float fce = fi[k][1] * fi[k][1];
    float fc2 = fi[k][3] * fi[k][3];
    float hup = hb2 + yi[k][3] * (1 - sqrtf(1 - xup * xup));
    float fup = xup * xup * fc2;
    float flow = xlow * xlow * fce;
    float asp = 0;
    if (hup - hlow > 0) asp = (fup - flow) / (hup - hlow);
    float fc1 = 0, hb1 = 0, ht1 = 0, s1 = 0;
    int lin = 0;
    if (fi[k][2] > 0) {
        fc1 = fi[k][2] * fi[k][2];
        hb1 = hi[k][2] - yi[k][2];
        ht1 = hi[k][2] + yi[k][2];
        /* Height of F2 at the F1 critical frequency. */
        float htw = hb2 + yi[k][3] * (1 - sqrtf(1 - fc1 / fc2));
        bool parabolic = false;
        if (htw > hi[k][2] + 0.001f) {
            parabolic = true;
        } else {
            float ys = htw - hb1;
            ys = MAX(1, ys);
            s1 = fc1 / ys;
            hi[k][2] = htw;
            yi[k][2] = ys;
            if (hb2 - hb1 < 0) {
                yi[k][2] = hi[k][2] - hb2;
                parabolic = true;
            } else {
                lin = 1;
                fsecv[k] = sqrtf(flow);
                float denom = 1 - (fi[k][1] / fi[k][2]) * (fi[k][1] / fi[k][2]);
                denom = MAX(0.17f, denom);
                float yb = (hi[k][2] - hi[k][1]) / denom;
                if (ys - yb >= 0) {
                    ys = yb;
                    yi[k][2] = ys;
                    s1 = fc1 / ys;
                    hb1 = hi[k][1];
                }
                ht1 = htw;
            }
        }
        if (parabolic) {
            lin = 0;
            yi[k][2] = MIN(yi[k][2], hi[k][2] - hi[k][1] + 1);
            fsecv[k] = -1;
        }
    }
    /* D region tail. */
    float hd = 70;
    float xtail = 0.85f;
    float hex = hi[k][1] - xtail * yi[k][1];
    float fnx = 1 - xtail * xtail;
    float alp = 2 * (hi[k][1] - hex) / (fnx * yi[k][1] * yi[k][1]);
    float fsq = fnx * expf(-alp * (hex - hd));
    htr[1][1] = hd;
    htr[1][5] = hex;
    float hdif = (htr[1][5] - htr[1][1]) * 0.25f;
    hdif = MAX(0, hdif);
    htr[1][4] = htr[1][5] - MIN(1.0f, hdif);
    htr[1][2] = htr[1][1] + hdif;
    htr[1][3] = (htr[1][2] + htr[1][4]) * 0.5f;
    htr[1][11] = hi[k][1];
    hdif = (htr[1][11] - htr[1][5]) / 6;
    for (int ih = 6; ih <= 10; ih++) htr[1][ih] = htr[1][ih - 1] + hdif;
    htr[1][17] = hi[k][1] + yi[k][1];
    hdif = (htr[1][17] - htr[1][11]) / 6;
    for (int ih = 12; ih <= 16; ih++) htr[1][ih] = htr[1][ih - 1] + hdif;
    htr[1][11] = 0.5f * (htr[1][10] + htr[1][12]);
    htr[1][50] = hi[k][3];
    bool withF1 = false;
    if (fi[k][2] > 0) {
        hb2 = hi[k][3] - yi[k][3];
        hb1 = hi[k][2] - yi[k][2] + 0.00001f;
        withF1 = hb2 - hb1 > 0;
    }
    if (!withF1) {
        htr[1][18] = hi[k][3] - yi[k][3];
        hdif = (htr[1][50] - htr[1][18]) / 32;
        for (int ih = 19; ih <= 49; ih++) htr[1][ih] = htr[1][ih - 1] + hdif;
    } else {
        htr[1][18] = hi[k][2] - yi[k][2];
        htr[1][18] = MAX(htr[1][18], htr[1][17] + 1);
        htr[1][28] = hi[k][2];
        hdif = (htr[1][28] - htr[1][18]) / 10;
        for (int ih = 19; ih <= 27; ih++) htr[1][ih] = htr[1][ih - 1] + hdif;
        hdif = (htr[1][50] - htr[1][28]) / 22;
        for (int ih = 29; ih <= 49; ih++) htr[1][ih] = htr[1][ih - 1] + hdif;
    }
    hb1 = MAX(hi[k][1], hi[k][2] - yi[k][2]);
    for (int ih = 1; ih <= 50; ih++) {
        float fnd = 0, fne = 0, fn1 = 0, fn2 = 0, fnval = 0;
        float h = htr[1][ih];
        if (h - hlow > 0 && h - hup < 0) fnval = fup + asp * (h - hup);
        if (h - hex >= 0) {
            if (h - hte <= 0) {
                float z = (h - hi[k][1]) / yi[k][1];
                fne = fce * (1 - z * z);
            }
        } else {
            fnd = fce * fsq * expf(alp * (h - hd));
        }
        if (fi[k][2] > 0 && hb1 - h <= 0 && h - ht1 <= 0) {
            if (lin <= 0) {
                float z = (h - hi[k][2]) / yi[k][2];
                fn1 = fc1 * (1.0f - z * z);
            } else {
                fn1 = s1 * (h - (hi[k][2] - yi[k][2]));
            }
        }
        if (hb2 - h <= 0) {
            float z = (h - hi[k][3]) / yi[k][3];
            fn2 = fc2 * (1.0f - z * z);
        }
        fnsq[1][ih] = MAX(MAX(MAX(MAX(fnd, fne), fnval), fn1), fn2);
    }
}

/* GENION: the vertical ionogram (frequency, true and virtual height) for control point `k`. */
static void genion(int k) {
    float xtail = 0.85f;
    float fex = fi[k][1] * sqrtf(1 - xtail * xtail);
    fvert[k][1] = 0.01f;
    fvert[k][4] = fex;
    float fdif = (fvert[k][4] - fvert[k][1]) / 3;
    fvert[k][2] = fvert[k][1] + fdif;
    fvert[k][3] = fvert[k][2] + fdif;
    fvert[k][9] = 0.957f * fi[k][1];
    fvert[k][10] = 0.99f * fi[k][1];
    fdif = (fvert[k][9] - fvert[k][4]) / 5;
    fvert[k][5] = fvert[k][4] + fdif;
    fvert[k][6] = fvert[k][5] + fdif;
    fvert[k][7] = fvert[k][6] + fdif;
    fvert[k][8] = fvert[k][7] + fdif;
    fvert[k][11] = 1.05f * fi[k][1];
    fvert[k][30] = 0.99f * fi[k][3];
    fvert[k][29] = 0.98f * fi[k][3];
    fvert[k][28] = 0.96f * fi[k][3];
    fvert[k][27] = 0.92f * fi[k][3];
    if (fi[k][2] <= 0) {
        fdif = (fvert[k][27] - fvert[k][11]) / 16;
        for (int i = 12; i <= 26; i++) fvert[k][i] = fvert[k][i - 1] + fdif;
    } else {
        fvert[k][20] = 0.99f * fi[k][2];
        fdif = (fvert[k][20] - fvert[k][11]) / 9;
        for (int i = 12; i <= 19; i++) fvert[k][i] = fvert[k][i - 1] + fdif;
        fvert[k][21] = 1.01f * fi[k][2];
        fdif = (fvert[k][27] - fvert[k][21]) / 6;
        for (int i = 22; i <= 26; i++) fvert[k][i] = fvert[k][i - 1] + fdif;
    }
    /* IEDP is always negative here: integrate the full profile. */
    for (int i = 1; i <= 30; i++) {
        Heights heights = gethp(fvert[k][i]);
        hprim[k][i] = heights.hp;
        htrue[k][i] = heights.ht;
    }
}

/* F2DIS: standard deviation of the F2 MUF from the F2 M(3000) decile tables. */
static float f2dis(float fmuf, float ssn, float clat, float freq, float abb) {
    float cl = clat * 57.29577f;
    int icc = fint(abb / 4.0f + 1.55f);
    if (icc > 6) icc = 1;
    int i = freq <= fmuf ? 8 : 0;
    int icl = fint(9.5f - ABS(cl) / 10);
    if (icl < 1) icl = 1;
    if (icl > 8) icl = 8;
    int iz = icl + i;
    int j = 2;
    if (ssn <= 50) j = 1;
    if (ssn > 100) j = 3;
    if (cl <= 0) j = j + 3;
    float sig = ABS(fmuf - f2d[icc][j][iz] * fmuf) / 1.28f;
    if (sig <= 0.001f) sig = 0.001f;
    return sig;
}

/* The hop geometry CURMUF repeats for each layer: the take-off angle
 * and the sine of the incidence angle for the fewest hops that clear
 * the minimum angle. */

static HopGeometry hopGeometry(float hp) {
    float dele = MAX(0.0f, amind);
    float del = dele * d2r;
    float phe = asinf(rz * cosf(del) / (rz + hp));
    int nhops = fint(0.5f * gcdkm / ((pio2 - del - phe) * rz));
    float psi = gcdkm / (2 * rz);
    float xhops = (float)(nhops + 1);
    psi = psi / xhops;
    return (HopGeometry){xhops, cosf(psi), sinf(psi)};
}

/* CURMUF: MUF of each layer and of the circuit (sporadic E kept separate). */
static void curmuf(void) {
    float fqdel = 0.1f;
    int nfq = 4;
    float ae = 0.5f, a1 = 0.5f, a2 = 0.5f;
    float dzf = 2000, bex = 9.5f;
    int kt = 1;
    int kr = kfx < 2 ? 1 : (kfx == 2 ? 2 : 3);
    /* Select the controlling sample area. */
    int ks;

    if (kr < 2) {
        ks = kt;
    } else if (kr == 2) {
        ks = fi[kt][1] - fi[kr][1] <= 0 ? kt : kr;
    } else {
        if (ABS(fi[kt][3] - fi[kr][3]) - 0.01f <= 0) {
            ks = fi[kt][1] - fi[kr][1] <= 0 ? kt : kr;
        } else if (fi[kt][3] - fi[kr][3] < 0) {
            ks = kt;
        } else {
            ks = kr;
        }
    }
    lecden(ks);
    /* Tangent frequencies. */
    float xte = 1.0f / sqrtf(1.0f + ae * yi[ks][1] / hi[ks][1]);
    float fxe = xte * fi[ks][1];
    float fx1 = 0;
    if (fi[ks][2] > 0) {
        float xt1 = 1.0f / sqrtf(1.0f + a1 * yi[ks][2] / hi[ks][2]);
        fx1 = xt1 * fi[ks][2];
    }
    float xt2 = 1.0f / sqrtf(1.0f + a2 * yi[ks][3] / hi[ks][3]);
    float fx2 = xt2 * fi[ks][3];
    if (gcdkm - dzf < 0) {
        float a = -1 + 1 / xt2;
        float beta = 1 + a * expf(-bex * gcdkm / dzf);
        fx2 = beta * fx2;
        xt2 = xt2 * beta;
    }

    /* E layer. */
    Heights e = gethp(fxe);
    float hpe = e.hp;
    float hte = e.ht;
    HopGeometry geometry = hopGeometry(hpe);
    float psi = gcdkm / (2 * rz) / geometry.xhops;
    float tanp = geometry.spsi / (1 - geometry.cpsi + hpe / rz);
    float phe = atanf(tanp);
    float del = pio2 - phe - psi;
    float cdel = cosf(del);
    float sphe = rz * cdel / (rz + hte);
    float secp = 1 / sqrtf(1 - sphe * sphe);
    emuf[it] = fxe * secp;
    float dele = del * r2d;
    sigl[1] = MAX(0.01f, 0.1f * emuf[it]);
    sigu[1] = sigl[1];
    delmuf[1] = dele;
    hpmuf[1] = hpe;
    htmuf[1] = hte;
    fvmuf[1] = fxe;
    afmuf[1] = 0;
    nhopmf[1] = (int)(geometry.xhops);
    yfot[1] = emuf[it] - 1.28f * sigl[1];
    yhpf[1] = emuf[it] + 1.28f * sigu[1];
    ymuf[1] = emuf[it];

    /* F2 layer. */
    Heights f2 = gethp(fx2);
    float hp2 = f2.hp;
    float ht2 = f2.ht;
    geometry = hopGeometry(hp2);
    psi = gcdkm / ((2 * rz) * geometry.xhops);
    tanp = geometry.spsi / (1 - geometry.cpsi + hp2 / rz);
    phe = atanf(tanp);
    del = pio2 - phe - psi;
    cdel = cosf(del);
    sphe = rz * cdel / (rz + ht2);
    secp = 1 / sqrtf(1 - sphe * sphe);
    float fob1 = fx2 * secp;
    int ntry = 0;
    float fob2 = fob1;
    float xhp = (hp2 - ht2) / rz;
    float hpx2 = hp2;
    while (true) {
        fob1 = fob2;
        /* Correction to Martyn's theorem. */
        float xmut = sphe * sphe;
        float xfsq = fob1 * fob1 / (fi[ks][3] * fi[ks][3]);
        float sph = xfsq * xmut * xhp * (ht2 + 2 * (rz + ht2) * xhp);
        hpx2 = hp2 + sph;
        tanp = geometry.spsi / (1 - geometry.cpsi + hpx2 / rz);
        phe = atanf(tanp);
        del = pio2 - phe - psi;
        cdel = cosf(del);
        sphe = rz * cdel / (rz + ht2);
        secp = 1 / sqrtf(1 - sphe * sphe);
        fob2 = fx2 * secp;
        ntry = ntry + 1;
        if (ABS(fob2 - fob1) - fqdel <= 0) break;
        if (nfq - ntry < 0) break;
    }
    f2muf[it] = fob2;
    float del2 = del * r2d;
    freq = 0.9f * f2muf[it];
    float sig = f2dis(f2muf[it], ssn, clat[ks], freq, clck[ks]);
    sigl[3] = MAX(0.01f, sig);
    freq = 1.1f * f2muf[it];
    sig = f2dis(f2muf[it], ssn, clat[ks], freq, clck[ks]);
    sigu[3] = MAX(0.01f, sig);
    delmuf[3] = del2;
    hpmuf[3] = hpx2;
    htmuf[3] = ht2;
    fvmuf[3] = fx2;
    afmuf[3] = 0;
    nhopmf[3] = (int)(geometry.xhops);
    yfot[3] = f2muf[it] - 1.28f * sigl[3];
    ymuf[3] = f2muf[it];
    yhpf[3] = f2muf[it] + 1.28f * sigu[3];

    if (fi[ks][2] <= 0) {
        /* No F1 layer: copy the E layer. */
        f1muf[it] = emuf[it];
        sigl[2] = sigl[1];
        sigu[2] = sigu[1];
        delmuf[2] = delmuf[1];
        hpmuf[2] = hpmuf[1];
        htmuf[2] = htmuf[1];
        fvmuf[2] = fvmuf[1];
        afmuf[2] = afmuf[1];
        nhopmf[2] = nhopmf[1];
        yfot[2] = yfot[1];
        ymuf[2] = ymuf[1];
        yhpf[2] = yhpf[1];
    } else {
        Heights f1 = gethp(fx1);
        float hp1 = f1.hp;
        float ht1 = f1.ht;
        geometry = hopGeometry(hp1);
        psi = gcdkm / (2 * rz) / geometry.xhops;
        tanp = geometry.spsi / (1 - geometry.cpsi + hp1 / rz);
        phe = atanf(tanp);
        del = pio2 - phe - psi;
        cdel = cosf(del);
        sphe = rz * cdel / (rz + ht1);
        secp = 1 / sqrtf(1 - sphe * sphe);
        fob1 = fx1 * secp;
        ntry = 0;
        fob2 = fob1;
        xhp = (hp1 - ht1) / rz;
        float hpy2 = hp1;
        while (true) {
            fob1 = fob2;
            float xfsq = fob1 * fob1 / (fi[ks][2] * fi[ks][2]);
            float xmut = sphe * sphe;
            float sph = xfsq * xmut * xhp * (ht1 + 2 * (rz + ht1) * xhp);
            hpy2 = hp1 + sph;
            tanp = geometry.spsi / (1 - geometry.cpsi + hpy2 / rz);
            phe = atanf(tanp);
            del = pio2 - phe - psi;
            cdel = cosf(del);
            sphe = rz * cdel / (rz + ht1);
            secp = 1 / sqrtf(1 - sphe * sphe);
            fob2 = fx1 * secp;
            ntry = ntry + 1;
            if (ABS(fob2 - fob1) - fqdel <= 0) break;
            if (nfq - ntry < 0) break;
        }
        f1muf[it] = fob2;
        float del1 = del * r2d;
        sigl[2] = MAX(0.01f, 0.1f * f1muf[it]);
        sigu[2] = sigl[2];
        delmuf[2] = del1;
        hpmuf[2] = hpy2;
        htmuf[2] = ht1;
        fvmuf[2] = fx1;
        afmuf[2] = 0;
        nhopmf[2] = (int)(geometry.xhops);
        yfot[2] = f1muf[it] - 1.28f * sigl[2];
        ymuf[2] = f1muf[it];
        yhpf[2] = f1muf[it] + 1.28f * sigu[2];
    }

    /* Sporadic E MUF, for a reflection probability of one half. */
    float dels = MAX(0.0f, amind);
    esmuf[it] = 1000;
    int ksx = 1;
    float tdelx = 0, secpx = 0, hop = 0;
    for (int k = 1; k <= km; k++) {
        if (fs[k][2] <= 0) continue;
        del = dels * d2r;
        phe = asinf(rz * cosf(del) / (rz + hs[k]));
        int nhops = fint(0.5f * gcdkm / ((pio2 - del - phe) * rz));
        hop = (float)(nhops + 1);
        psi = 0.5f * gcd / hop;
        float tdel = (cosf(psi) - rz / (rz + hs[k])) / sinf(psi);
        cdel = 1 / sqrtf(1 + tdel * tdel);
        sphe = rz * cdel / (rz + hs[k]);
        secp = 1 / sqrtf(1 - sphe * sphe);
        float esd = fs[k][2] * secp;
        if (esmuf[it] - esd > 0) {
            esmuf[it] = esd;
            ksx = k;
            tdelx = tdel;
            secpx = secp;
        }
    }
    if (esmuf[it] - 1000 >= 0) {
        delmuf[4] = 0;
        hpmuf[4] = 0;
        htmuf[4] = 0;
        fvmuf[4] = 0;
        afmuf[4] = 0;
        nhopmf[4] = 0;
        yfot[4] = 0;
        ymuf[4] = 0;
        yhpf[4] = 0;
        sigl[4] = 0;
        sigu[4] = 0;
        esmuf[it] = 0;
    } else {
        delmuf[4] = atanf(tdelx) * r2d;
        hpmuf[4] = hs[ksx];
        htmuf[4] = hpmuf[4];
        fvmuf[4] = fs[ksx][2];
        afmuf[4] = 0;
        nhopmf[4] = (int)hop;
        ymuf[4] = esmuf[it];
        float xes = fi[ks][1] - fs[ksx][1];
        float zdif = 0.1f;
        float fzero = 0.1f;
        sigu[4] = (fs[ksx][3] - fs[ksx][2]) / 1.28f;
        float sigb = (fs[ksx][2] - fs[ksx][1]) / 1.28f;
        float sigz = (fs[ksx][2] - fzero) / 3.1f;
        if (xes + zdif < 0) {
            sigl[4] = sigb;
        } else if (xes - zdif < 0) {
            sigl[4] = sigb + ((xes + zdif) / (2 * zdif)) * (sigu[4] - sigb);
        } else {
            sigl[4] = sigu[4];
        }
        sigl[4] = MIN(sigl[4], sigz);
        fs[ksx][1] = fs[ksx][2] - 1.28f * sigl[4];
        sigl[4] = sigl[4] * secpx;
        sigu[4] = sigu[4] * secpx;
        yfot[4] = esmuf[it] - 1.28f * sigl[4];
        yhpf[4] = esmuf[it] + 1.28f * sigu[4];
    }

    /* Circuit MUF (sporadic E not included). */
    fot[it] = MAX(MAX(yfot[1], yfot[2]), yfot[3]);
    allmuf[it] = MAX(MAX(emuf[it], f1muf[it]), f2muf[it]);
    hpf[it] = MAX(MAX(yhpf[1], yhpf[2]), yhpf[3]);
    if (emuf[it] - allmuf[it] >= 0) {
        angmuf[it] = delmuf[1];
        modmuf = 1;
    } else if (f1muf[it] - allmuf[it] >= 0) {
        angmuf[it] = delmuf[2];
        modmuf = 2;
    } else {
        angmuf[it] = delmuf[3];
        modmuf = 3;
    }
}

/* ------------------------------------------------------------------------ Noise, penetration angles and the rays through each layer */

/* GENOIS: combine atmospheric, galactic and man-made noise into the
 * median noise power and its deciles (ITS Report 87-212, with the
 * Caruana modification). */
static void genois(void) {
    float dfac = 7.87384f, bfac = 30.99872f;
    double cfac = (double)((float)(5.56765f));
    float dume = MIN(freq, 55);
    /* Atmospheric noise, interpolated between the two local time blocks. */
    NoiseFamily first = genfam(rlat, kj, dume, atnu);
    NoiseFamily second = genfam(rlat, jk, dume, atny);
    float slop = ABS(cc - tm) / 4;
    float atnos = first.fa + (second.fa - first.fa) * slop;
    float dua = first.dua + (second.dua - first.dua) * slop;
    float dla = first.dla + (second.dla - first.dla) * slop;
    float sma = first.dms + (second.dms - first.dms) * slop;
    float sua = first.dus + (second.dus - first.dus) * slop;
    float sla = first.dls + (second.dls - first.dls) * slop;
    double au1 = (double)(expf((dua / dfac) * (dua / dfac) + (atnos / 4.34294f)));
    double vu1 = au1 * au1 * (double)(expf(dua * dua / bfac) - 1);
    double al1 = (double)(expf((dla / dfac) * (dla / dfac) + (atnos / 4.34294f)));
    double vl1 = al1 * al1 * (double)(expf(dla * dla / bfac) - 1);

    /* Galactic noise. */
    gnos = 52 - 23 * log10f(freq);
    float dug = 2, dlg = 2, smg = 0.5f, sug = 0.2f, slg = 0.2f;
    bool galactic = true;
    double au2 = (double)(expf((dug / dfac) * (dug / dfac) + (gnos / 4.34294f)));
    double vu2 = au2 * au2 * (double)(expf(dug * dug / bfac) - 1);
    double al2 = (double)(expf((dlg / dfac) * (dlg / dfac) + (gnos / 4.34294f)));
    double vl2 = al2 * al2 * (double)(expf(dlg * dlg / bfac) - 1);
    if (freq <= fi[kfx][3]) {
        /* Galactic noise does not penetrate the ionosphere. */
        galactic = false;
        gnos = 0;
        au2 = 0;
        vu2 = 0;
        al2 = 0;
        vl2 = 0;
    }

    /* Man-made noise. */
    static const float xnint[] = {76.8f, 72.5f, 67.2f, 53.6f, 83.2f, 65.2f};
    static const float conn[] = {27.7f, 27.7f, 27.7f, 28.6f, 37.5f, 29.1f};
    int man = noise;
    float xnois = (float)man;
    int ma = ABS(man);
    znoise = xnois;
    if (man > 0) {
        /* A 3 MHz level in dB below one watt, converted to Fa at 1 MHz and then to the frequency. */
        xnois = 204.0f - xnois + 13.22f;
        xnois = xnois - 27.7f * log10f(freq);
    } else {
        if (man == 0) ma = 4;
        ma = MIN(4, ma);
        xnois = xnint[ma - 1] - conn[ma - 1] * log10f(freq);
        znoise = 204.0f - xnint[ma - 1] + conn[ma - 1] * log10f(3);
    }
    float dum = 9.7f, dlm = 6, sum = 1.5f, smm = 5.4f, slm = 1.5f;
    double au3 = (double)(expf((dum / dfac) * (dum / dfac) + (xnois / 4.34294f)));
    double vu3 = au3 * au3 * (double)(expf(dum * dum / bfac) - 1);
    double al3 = (double)(expf((dlm / dfac) * (dlm / dfac) + (xnois / 4.34294f)));
    double vl3 = al3 * al3 * (double)(expf(dlm * dlm / bfac) - 1);

    double vu = vu1 + vu2 + vu3;
    double vl = vl1 + vl2 + vl3;
    double au = au1 + au2 + au3;
    double al = al1 + al2 + al3;

    float reff = gain(2, 0, freq).eff;
    for (int im = 1; im <= 6; im++) eff[im] = reff;

    atnos = atnos - 204;
    gnos = gnos - 204;
    xnois = xnois - 204;
    float rnse = 4.34294f * logf(powf(10, atnos * 0.1f) + powf(10, gnos * 0.1f) + powf(10, xnois * 0.1f));

    double sigtsqu = log(1 + vu / (au * au));
    double sigtsql = log(1 + vl / (al * al));
    if (!(dua <= 12 && dla <= 12)) {
        /* Keep Spaulding's method from breaking down when the deciles are wide. */
        double dxx = (double)(rnse);
        dxx = dxx + 204;
        double dxx2 = 2 * (log(au) - dxx / 4.34294);
        double dxx3 = 2 * (log(al) - dxx / 4.34294);
        if (sigtsqu > dxx2 && dxx2 > 0) sigtsqu = dxx2;
        if (sigtsql > dxx3 && dxx3 > 0) sigtsql = dxx3;
    }
    float xrnse = (float)((double)((float)(4.34294f)) * (log(au) - sigtsqu / 2) - 204);
    du = (float)(cfac * sqrt(sigtsqu));
    dl = (float)(cfac * sqrt(sigtsql));

    float qpa = powf(10, (atnos - xrnse) * 0.1f);
    float qpg = powf(10, (gnos - xrnse) * 0.1f);
    if (!galactic) qpg = 0;
    float qpm = powf(10, (xnois - xrnse) * 0.1f);
    sigm = sqrtf((qpa * sma) * (qpa * sma) + (qpg * smg) * (qpg * smg) + (qpm * smm) * (qpm * smm));

    float pv = qpa * expf((dua - du) * 0.23026f);
    float sygu1 = (pv * sua) * (pv * sua) + ((pv - qpa) * sma) * ((pv - qpa) * sma);
    pv = qpg * expf((dug - du) * 0.23026f);
    float sygu2 = (pv * sug) * (pv * sug) + ((pv - qpg) * smg) * ((pv - qpg) * smg);
    pv = qpm * expf((dum - du) * 0.23026f);
    float sygu3 = (pv * sum) * (pv * sum) + ((pv - qpm) * smm) * ((pv - qpm) * smm);
    sxgu = sqrtf(sygu1 + sygu2 + sygu3);

    pv = qpa * expf((dla - dl) * 0.23026f);
    float sygl1 = (pv * sla) * (pv * sla) + ((pv - qpa) * sma) * ((pv - qpa) * sma);
    pv = qpg * expf((dlg - dl) * 0.23026f);
    float sygl2 = (pv * slg) * (pv * slg) + ((pv - qpg) * smg) * ((pv - qpg) * smg);
    pv = qpm * expf((dlm - dl) * 0.23026f);
    float sygl3 = (pv * slm) * (pv * slm) + ((pv - qpm) * smm) * ((pv - qpm) * smm);
    sxgl = sqrtf(sygl1 + sygl2 + sygl3);

    rcnse = xrnse;
    xnoise = xnois;
}

/* PENANG: the elevation angle at which the operating frequency
 * penetrates each layer. */
static void penang(int k) {
    float fmhz = freq;
    float ht = htrue[k][10];
    float fv = fvert[k][10];
    float frat = fv / freq;
    frat = frat * frat;
    if (frat - 0.9999f >= 0) {
        delpen[k][1] = 89.9f;
        delpen[k][2] = 90.0f;
        delpen[k][3] = 90.0f;
        return;
    }
    float cdel = (rz + ht) * sqrtf(1 - frat) / rz;
    delpen[k][1] = cdel - 0.999999f <= 0 ? acosf(cdel) * r2d : 0;
    if (fi[k][2] <= 0) {
        delpen[k][2] = delpen[k][1];
    } else {
        ht = htrue[k][20];
        fv = fvert[k][20];
        frat = fv / freq;
        frat = frat * frat;
        if (frat - 0.9999f >= 0) {
            delpen[k][2] = 89.9f;
            delpen[k][3] = 90;
            return;
        }
        cdel = (rz + ht) * sqrtf(1 - frat) / rz;
        delpen[k][2] = cdel - 0.999999f <= 0 ? acosf(cdel) * r2d : 0;
    }
    if (fvert[k][30] - freq + 0.0001f >= 0) {
        delpen[k][3] = 89.9f;
        return;
    }
    float r28 = fvert[k][28] / fmhz;
    float r29 = fvert[k][29] / fmhz;
    float r30 = fvert[k][30] / fmhz;
    float xm28 = (rz + htrue[k][28]) * sqrtf(1.0f - r28 * r28);
    float xm29 = (rz + htrue[k][29]) * sqrtf(1.0f - r29 * r29);
    float xm30 = (rz + htrue[k][30]) * sqrtf(1.0f - r30 * r30);
    if (xm30 - xm29 >= 0) {
        cdel = xm30 - xm28 < 0 ? xm28 / rz : xm30 / rz;
    } else {
        cdel = xm29 - xm28 < 0 ? xm28 / rz : xm29 / rz;
    }
    if (cdel - 0.999999f <= 0) {
        delpen[k][3] = acosf(cdel) * r2d;
    } else {
        delpen[k][3] = 0;
        dskpkm[k] = -1;
        dmaxkm[k] = -1;
    }
}

/* FINDF: every ray at the operating frequency through control point
 * `k`, with the layer cusps inserted, plus the skip and maximum distance. */
static void findf(int k) {
    int jfhz = fint(1000 * freq);
    dmaxkm[k] = 0;
    dskpkm[k] = 10000;
    for (int i = 1; i <= 45; i++) {
        hpflx[k][i] = 0;
        delfx[k][i] = 0;
        gdflx[k][i] = 0;
    }
    float fc2 = fi[k][3] * fi[k][3];
    penang(k);
    int iaIndex = 0;
    int iaf = 1;
    int icusp = -1;
    int il = 1;
    int ih = 1;
    int ilow = 1;
    int ihigh = 10;
    float fv = 0, hpValue = 0;
    int label = l275;
    while (true) {
        switch (label) {
            case l225: {
                ih = 11;
                ilow = 11;
                if (fi[k][2] <= 0) {
                    il = 3;
                    icusp = -1;
                    ihigh = 30;
                } else {
                    il = 2;
                    icusp = -1;
                    ihigh = 20;
                }
                label = l275;
                break;
            }
            case l255: {
                il = 3;
                icusp = -1;
                ilow = ihigh + 1;
                ihigh = 30;
                ih = 21;
                label = l275;
                break;
            }
            case l265: {
                label = il == 1 ? l225 : (il == 2 ? l255 : l400);
                break;
            }
            case l275: {
                if (delpen[k][il] <= 0) {
                    label = l265;
                    continue;
                }
                if (delpen[k][il] - 89.99f > 0) {
                    label = l400;
                    continue;
                }
                iaIndex = iaIndex + 1;
                if (iaIndex - nang > 0) {
                    label = l400;
                    continue;
                }
                label = delpen[k][il] - ang[iaIndex] <= 0 ? l345 : l305;
                break;
            }
            case l305: {
                if (ifob[k][ilow][iaIndex] - jfhz >= 0) {
                    label = l325;
                    continue;
                }
                if (ih - ihigh >= 0) {
                    label = l275;
                    continue;
                }
                int difference = ifob[k][ih][iaIndex] - jfhz;
                if (difference == 0) {
                    label = l325;
                    continue;
                }
                if (difference > 0) {
                    ih = ih + 1;
                    continue;
                }
                if (ifob[k][ih + 1][iaIndex] - jfhz < 0) {
                    ih = ih + 1;
                    continue;
                }
                label = l340;
                break;
            }
            case l325: {
                delfx[k][iaf] = ang[iaIndex];
                htflx[k][iaf] = htrue[k][ih];
                afflx[k][iaf] = afac[k][ih];
                fv = fvert[k][ih];
                hpValue = hprim[k][ih];
                imode[k][iaf] = il;
                label = l375;
                break;
            }
            case l340: {
                float slopd = (float)(ifob[k][ih + 1][iaIndex] - ifob[k][ih][iaIndex]);
                slopd = MAX(1, slopd);
                float slope = (float)(jfhz - ifob[k][ih][iaIndex]);
                slope = slope / slopd;
                htflx[k][iaf] = htrue[k][ih] + slope * (htrue[k][ih + 1] - htrue[k][ih]);
                fv = fvert[k][ih] + slope * (fvert[k][ih + 1] - fvert[k][ih]);
                delfx[k][iaf] = ang[iaIndex];
                hpValue = hprim[k][ih] + slope * (hprim[k][ih + 1] - hprim[k][ih]);
                afflx[k][iaf] = afac[k][ih] + slope * (afac[k][ih + 1] - afac[k][ih]);
                imode[k][iaf] = il;
                label = l375;
                break;
            }
            case l345: {
                /* Insert the cusp at the penetration angle. */
                delfx[k][iaf] = delpen[k][il];
                htflx[k][iaf] = htrue[k][ihigh];
                afflx[k][iaf] = afac[k][ihigh];
                fv = fvert[k][ihigh];
                hpValue = hprim[k][ihigh];
                iaIndex = iaIndex - 1;
                icusp = 0;
                imode[k][iaf] = il;
                label = l375;
                break;
            }
            case l350: {
                if (il - 3 >= 0) {
                    label = l400;
                    continue;
                }
                if (delpen[k][il] - 89.9f >= 0) {
                    label = l400;
                    continue;
                }
                /* Insert the cusp for the next layer. */
                delfx[k][iaf] = delfx[k][iaf - 1] + 0.001f;
                htflx[k][iaf] = htrue[k][ihigh + 1];
                afflx[k][iaf] = afac[k][ihigh + 1];
                fv = fvert[k][ihigh + 1];
                hpValue = hprim[k][ihigh + 1];
                icusp = 1;
                imode[k][iaf] = fi[k][2] <= 0 ? 3 : il + 1;
                label = l375;
                break;
            }
            case l375: {
                /* Correct Martyn's theorem for a spherical ionosphere. */
                float del = delfx[k][iaf] * d2r;
                float rcosd = rz * cosf(del);
                float xfsq = freq * freq / fc2;
                float ht = htflx[k][iaf];
                float xmut = 1 - fv * fv / (freq * freq);
                float xhp = (hpValue - ht) / rz;
                float sph = xfsq * xmut * xhp * (ht + 2 * (rz + ht) * xhp);
                hpValue = hpValue + sph;
                float phe = rcosd / (rz + hpValue);
                phe = asinf(phe);
                float gdr = 2 * rz * (pio2 - del - phe);
                gdflx[k][iaf] = gdr;
                hpflx[k][iaf] = hpValue;
                fvflx[k][iaf] = fv;
                if (dskpkm[k] - gdr > 0) {
                    dskpkm[k] = gdr;
                    delskp[k] = delfx[k][iaf];
                    htskp[k] = ht;
                    hpskp[k] = hpValue;
                    fvskp[k] = fv;
                    iskp[k] = il;
                }
                if (dmaxkm[k] - gdr <= 0 && delfx[k][iaf] - amind >= 0) dmaxkm[k] = gdr;
                iaftxr[k] = iaf;
                iaf = iaf + 1;
                if (iaf - 45 > 0) {
                    label = l400;
                    continue;
                }
                label = icusp < 0 ? l275 : (icusp == 0 ? l350 : l265);
                break;
            }
            case l400: {
                return;
            }
        }
    }
}

/* ------------------------------------------------------------------------ The modes for one number of hops (short path model) */

/* FDIST: find up to six ray sets in the reflectrix for the current hop distance. */
static void fdist(int k) {
    float dhopkm = ghop * rz;
    for (int im = 1; im <= 6; im++) {
        hpmod[k][im] = -1;
        itmod[k][im] = 5;
    }
    if (dhopkm >= dmaxkm[k]) return;
    int ih = 0;
    int il = 0;
    int label = l140;
    while (true) {
        switch (label) {
            case l140: {
                il = il + 1;
                label = l145;
                break;
            }
            case l145: {
                ih = ih + 1;
                if (ih > 44) {
                    label = done;
                    continue;
                }
                if (hpflx[k][ih + 1] <= 0) {
                    label = done;
                    continue;
                }
                float difference = gdflx[k][ih] - gdflx[k][ih + 1];
                if (difference < 0) {
                    float e = gdflx[k][ih] - dhopkm;
                    if (e > 0) continue;
                    if (e == 0) {
                        label = l165;
                        continue;
                    }
                    float f = dhopkm - gdflx[k][ih + 1];
                    if (f > 0) continue;
                    label = f == 0 ? l176 : l180;
                } else if (difference == 0) {
                    if (ABS(dhopkm - gdflx[k][ih]) <= 0.001f) continue;
                    label = l165;
                } else {
                    float e = gdflx[k][ih] - dhopkm;
                    if (e < 0) continue;
                    if (e == 0) {
                        label = l165;
                        continue;
                    }
                    float f = dhopkm - gdflx[k][ih + 1];
                    if (f < 0) continue;
                    label = f == 0 ? l176 : l180;
                }
                break;
            }
            case l176: {
                ih = ih + 1;
                label = l165;
                break;
            }
            case l165: {
                delmod[k][il] = delfx[k][ih];
                hpmod[k][il] = hpflx[k][ih];
                htmod[k][il] = htflx[k][ih];
                itmod[k][il] = imode[k][ih];
                afmod[k][il] = afflx[k][ih];
                fvmod[k][il] = fvflx[k][ih];
                label = l305;
                break;
            }
            case l180: {
                float dth2 = gdflx[k][ih + 1] - gdflx[k][ih];
                if (ABS(dth2) - 0.001f <= 0) {
                    label = l165;
                    continue;
                }
                float dth = dhopkm - gdflx[k][ih];
                /* Linear interpolation in the table. */
                float thet = 0.5f * dhopkm / rz;
                float hp1 = hpflx[k][ih];
                float hp2 = hpflx[k][ih + 1];
                float ht1 = htflx[k][ih];
                float ht2 = htflx[k][ih + 1];
                float hpValue = hp1 + (hp2 - hp1) * dth / dth2;
                float ht = ht1 + (ht2 - ht1) * dth / dth2;
                afmod[k][il] = afflx[k][ih] + (afflx[k][ih + 1] - afflx[k][ih]) * dth / dth2;
                hpmod[k][il] = hpValue;
                float st = sinf(thet);
                float tanp = st / (1 - cosf(thet) + hpValue / rz);
                float phe = atanf(tanp);
                /* Force correct geometry: the radiation angle, then Snell's law for FV. */
                delmod[k][il] = (pio2 - phe - thet) * r2d;
                float sphi = rz * cosf(delmod[k][il] * d2r) / (rz + ht);
                sphi = 1 - sphi * sphi;
                sphi = MAX(sphi, 0.000001f);
                fvmod[k][il] = freq * sqrtf(sphi);
                htmod[k][il] = ht;
                itmod[k][il] = imode[k][ih];
                label = l305;
                break;
            }
            case l305: {
                if (delmod[k][il] >= amind) {
                    label = il - 6 < 0 ? l140 : done;
                } else {
                    hpmod[k][il] = -ABS(hpmod[k][il]);
                    label = l145;
                }
                break;
            }
            case done: {
                return;
            }
        }
    }
}

/* INMUF: add over-the-MUF or zero-distance modes so every layer has a
 * candidate, then price all the modes with REGMOD. */
static void inmuf(int ihop) {
    float eps = 0.4001f;
    int k = jmode;
    bool ireset = false;
    int inm[4] = {0, -1, -1, -1};
    float osigl[4] = {0};
    float osigu[4] = {0};
    float oyfot[4] = {0};
    float oyhpf[4] = {0};
    float oymuf[4] = {0};
    int inum = 0;
    for (int im = 1; im <= 6; im++)
        if (hpmod[k][im] - 70 >= 0) {
            inum = inum + 1;
            inm[itmod[k][im]] = 1;
            delmod[k][inum] = delmod[k][im];
            hpmod[k][inum] = hpmod[k][im];
            htmod[k][inum] = htmod[k][im];
            fvmod[k][inum] = fvmod[k][im];
            afmod[k][inum] = afmod[k][im];
            itmod[k][inum] = itmod[k][im];
        }

    bool zeroDistance = delmuf[modmuf] >= 89.9f;
    bool finished = false;
    if (!zeroDistance) {
        for (int ily = 1; ily <= 3; ily++) {
            if (ily == 2 && fi[k][2] <= 0) continue;
            if (inum >= 5) break;
            if (inm[ily] < 0 && (freq + eps) >= ymuf[ily] && ihop == nhopmf[ily]) {
                /* Over the MUF: insert this layer's MUF mode. */
                inum = inum + 1;
                delmod[k][inum] = delmuf[ily];
                hpmod[k][inum] = hpmuf[ily];
                htmod[k][inum] = htmuf[ily];
                fvmod[k][inum] = fvmuf[ily];
                afmod[k][inum] = afmuf[ily];
                itmod[k][inum] = ily;
                inm[ily] = 1;
            }
        }
        if (ihop == nhopmf[modmuf]) {
            if (inum > 0) {
                finished = true;
            } else {
                zeroDistance = true;
            }
        }
    }
    if (!zeroDistance && !finished) {
        /* Find a new MUF for this number of hops. */
        ireset = true;
        for (int il = 1; il <= 3; il++) {
            osigl[il] = sigl[il];
            osigu[il] = sigu[il];
            oyfot[il] = yfot[il];
            oyhpf[il] = yhpf[il];
            oymuf[il] = ymuf[il];
        }
        for (int jh = 1; jh <= 3; jh++) {
            if (inum >= 5) break;
            if (inm[jh] > 0) continue;
            if (jh == 2 && fi[k][2] <= 0) continue;
            if (ihop <= nhopmf[jh]) continue;
            float fv = fvmuf[jh];
            float ht = htmuf[jh];
            float hpver = xlin(fv, fvert, hprim, 30, k);
            float xhp = (hpver - ht) / rz;
            float hpnow = hpver;
            float hop = (float)ihop;
            float psi = 0.5f * gcd / hop;
            float tdel = (cosf(psi) - rz / (rz + hpnow)) / sinf(psi);
            float cdel = 1 / sqrtf(1 + tdel * tdel);
            float sphe = rz * cdel / (rz + ht);
            float secp = 1 / sqrtf(1 - sphe * sphe);
            float esd = fv * secp;
            /* Correction to Martyn's theorem, as in CURMUF. */
            float fob1 = esd;
            float xmut = sphe * sphe;
            float xfsq = fob1 * fob1 / (fi[k][jh] * fi[k][jh]);
            float sph = xfsq * xmut * xhp * (ht + 2 * (rz + ht) * xhp);
            hpnow = hpver + sph;
            tdel = (cosf(psi) - rz / (rz + hpnow)) / sinf(psi);
            cdel = 1 / sqrtf(1 + tdel * tdel);
            sphe = rz * cdel / (rz + ht);
            secp = 1 / sqrtf(1 - sphe * sphe);
            esd = fv * secp;
            if (freq - esd + eps < 0) continue;
            ymuf[jh] = esd;
            sigl[jh] = esd * osigl[jh] / oymuf[jh];
            yfot[jh] = ymuf[jh] - 1.28f * sigl[jh];
            sigu[jh] = esd * osigu[jh] / oymuf[jh];
            yhpf[jh] = ymuf[jh] + 1.28f * sigu[jh];
            inum = inum + 1;
            delmod[k][inum] = atanf(tdel) * r2d;
            hpmod[k][inum] = hpnow;
            htmod[k][inum] = htmuf[jh];
            fvmod[k][inum] = fvmuf[jh];
            afmod[k][inum] = afmuf[jh];
            itmod[k][inum] = jh;
            ghop = 2 * psi;
        }
    }
    if (zeroDistance && inum < 6) {
        /* Very short distance: reproduce the vertical ionogram. */
        inum = inum + 1;
        float fv = freq - 0.001f;
        int found = 0;
        int ihx = 2;
        for (int ih = 2; ih <= 30; ih++) {
            ihx = ih;
            float difference = fv - fvert[k][ih];
            if (difference < 0) {
                found = 1;
                break;
            }
            if (difference == 0) {
                found = 2;
                break;
            }
        }
        if (found == 1) {
            float slope = fvert[k][ihx] - fvert[k][ihx - 1];
            if (slope > 0.01f) {
                float slp = (fv - fvert[k][ihx - 1]) / slope;
                delmod[k][inum] = 90;
                hpmod[k][inum] = hprim[k][ihx - 1] + (hprim[k][ihx] - hprim[k][ihx - 1]) * slp;
                htmod[k][inum] = htrue[k][ihx - 1] + (htrue[k][ihx] - htrue[k][ihx - 1]) * slp;
                fvmod[k][inum] = fv;
                afmod[k][inum] = afac[k][ihx - 1] + (afac[k][ihx] - afac[k][ihx - 1]) * slp;
            }
        } else if (found == 2) {
            delmod[k][inum] = 90;
            hpmod[k][inum] = hprim[k][ihx];
            htmod[k][inum] = htrue[k][ihx];
            fvmod[k][inum] = fvert[k][ihx];
            afmod[k][inum] = afac[k][ihx];
        }
        if (found != 0) {
            for (int ily = 1; ily <= 3; ily++) {
                if (ily == 2 && fi[k][2] <= 0) continue;
                if (htmod[k][inum] <= hi[k][ily]) {
                    itmod[k][inum] = ily;
                    inm[ily] = 1;
                    break;
                }
            }
        }
    }
    regmod();
    if (ireset) {
        for (int il = 1; il <= 3; il++) {
            sigl[il] = osigl[il];
            sigu[il] = osigu[il];
            yfot[il] = oyfot[il];
            yhpf[il] = oyhpf[il];
            ymuf[il] = oymuf[il];
        }
    }
}

/* REGMOD: transmission loss, signal power and signal-to-noise ratio
 * for each regular-layer mode at the current hop distance. */
static void regmod(void) {
    int k = jmode;
    int l = 2 * k - 1;
    float ac = 677.2f * acav;
    float bc = powf(freq + gyz[l], 1.98f);
    int ihop = fint(gcd / ghop + 0.01f);
    float hop = (float)ihop;
    hn[7] = -1;
    hp[7] = -1;
    for (int im = 1; im <= 6; im++) {
        hn[im] = -1;
        hp[im] = -1;
        if (hpmod[k][im] <= 0) continue;
        /* Free space loss relative to an isotropic radiator. */
        float del = d2r * delmod[k][im];
        del = MIN(del, 89.99f * d2r);
        float cdel = cosf(del);
        float psi = ghop * 0.5f;
        float phe = pio2 - psi - del;
        float path = 2 * (hpmod[k][im] + rz * (1 - cosf(psi))) / cosf(phe);
        path = ABS(path * hop);
        timed[im] = path / vofl;
        fslos[im] = 32.45f + 20 * log10f(path * freq);
        float obfu = 0, obfl = 0;
        if (fi[k][1] - fvmod[k][im] >= 0) {
            /* D-E mode. */
            float xnsq;
            if (htloss - htmod[k][im] <= 0) {
                xnsq = 10.2f;
            } else {
                float hnux = 61 + 3 * (htmod[k][im] - 70) / 18;
                xnsq = xnuz * expf(-2 * (hnux - 60) / hnu);
            }
            float heff = MIN(100, htmod[k][im]);
            float sinp = rz * cdel / (rz + heff);
            float secp = 1 / sqrtf(1 - sinp * sinp);
            abps[im] = secp * ac / (bc + xnsq);
            float xv = MAX(fvmod[k][im] / fi[k][1], xve);
            float adx = afe + bfe * logf(xv);
            secp = 1 / sinf(del + psi);
            adv[im] = secp * afmod[k][im] * (powf(fvmod[k][im] + gyz[l], 1.98f) + xnsq) / (bc + xnsq) + adx;
            obf[im] = 0;
        } else {
            /* F layer mode. */
            float xnsq = 10.2f;
            float sinp = rz * cdel / (rz + 100);
            float secp = 1 / sqrtf(1 - sinp * sinp);
            abps[im] = secp * ac / (bc + xnsq);
            secp = 1 / sinf(del + psi);
            adv[im] = secp * afmod[k][im] * (powf(fvmod[k][im] + gyz[l], 1.98f) + xnsq) / (bc + xnsq);
            /* Sporadic E obscuration. */
            obf[im] = 0;
            if (fs[k][2] > 0) {
                float fsdead = (float)ifob[k][3][1];
                fsdead = fsdead / 1000;
                fsdead = MIN(fsdead, 3);
                float fmhz = MAX(freq, fsdead);
                float sins = rz * cdel / (rz + hs[k]);
                float secs = 1 / sqrtf(1 - sins * sins);
                float esd = fs[k][2] * secs;
                float pros = prbmuf(fmhz, esd, ymuf[4], 4);
                pros = MIN(pros, 0.90f);
                obf[im] = -10 * log10f(1 - pros);
                esd = fs[k][1] * secs;
                pros = prbmuf(fmhz, esd, yfot[4], 4);
                pros = MIN(pros, 0.90f);
                obfu = -10 * log10f(1 - pros);
                pros = prbmuf(fmhz, esd, yhpf[4], 4);
                pros = MIN(pros, 0.9f);
                obfl = -10 * log10f(1 - pros);
            }
        }
        float y = 0;
        for (int ig = 1; ig <= km; ig++) y = y + groundLoss(ig, del, freq);
        grlos[im] = y / (float)km;
        tgain[im] = gain(1, del, freq).rain;
        Gain receive = gain(2, del, freq);
        rgain[im] = receive.rain;
        eff[im] = receive.eff;
        /* Only two hops count for the obscuration. */
        float hops = MIN(hop, 2);
        float xtlos = fslos[im] + hop * (abps[im] + adv[im]) + grlos[im] * (hop - 1) + hops * obf[im] + asm_ - rgain[im] - tgain[im];
        int ismod = itmod[k][im];
        float sphet = rz * cdel / (rz + htmod[k][im]);
        float cphet = 1 - sphet * sphet;
        cphet = MAX(0.000001f, cphet);
        cphet = sqrtf(cphet);
        /* MUFday, from the MUF for this hop rather than for the path. */
        psi = gcd / 2;
        psi = psi / hop;
        float cpsi = cosf(psi);
        float spsi = sinf(psi);
        float tanp = spsi / (1 - cpsi + hpmuf[ismod] / rz);
        phe = atanf(tanp);
        del = pio2 - phe - psi;
        cdel = cosf(del);
        float sphe = rz * cdel / (rz + htmuf[ismod]);
        float xmuf = fvmuf[ismod] / sqrtf(1 - sphe * sphe);
        prob[im] = prbmuf(freq, xmuf, ymuf[ismod], ismod);
        if (prob[im] < 0.0001f) {
            /* Extra loss, up to 24 dB, as MUFday becomes very small. */
            float xfac = prob[im] > 0 ? log10f(prob[im]) : -7;
            if (xfac > -4) xfac = -4;
            if (xfac < -7) xfac = -7;
            float ghlos = (xfac + 4) * 8;
            xtlos = xtlos - ghlos;
        }
        xmuf = fvmuf[ismod] / cphet;
        float pValue = prbmuf(freq, xmuf, ymuf[ismod], ismod);
        if (pValue <= 0.000001f) pValue = 0.000001f;
        float xls = -10 * log10f(pValue) / cphet;
        xtlos = xtlos + xls * hop;
        float cpr = fvmuf[ismod] / ymuf[ismod];
        float fvfot = yfot[ismod] * cpr;
        xmuf = fvfot / cphet;
        float pf = prbmuf(freq, xmuf, yfot[ismod], ismod);
        if (pf <= 0.000001f) pf = 0.000001f;
        float xlsl = -10 * log10f(pf) / cphet;
        float fvhpf = yhpf[ismod] * cpr;
        xmuf = fvhpf / cphet;
        pf = prbmuf(freq, xmuf, yhpf[ismod], ismod);
        if (pf <= 0.000001f) pf = 0.000001f;
        float xlsu = -10 * log10f(pf) / cphet;
        /* Deciles of signal level. */
        tllow[im] = dsl + hops * (obfl - obf[im]) + hop * (xlsl - xls);
        tlhgh[im] = dsu + hops * (obf[im] - obfu) + hop * (xls - xlsu);
        tllow[im] = MIN(tllow[im], 25);
        tlhgh[im] = MIN(tlhgh[im], 25);
        tloss[im] = xtlos;
        fldst[im] = 107.2f + pwrdb(freq) + 20 * log10f(freq) - xtlos - rgain[im];
        sigpow[im] = pwrdb(freq) - xtlos;
        sn[im] = sigpow[im] - rcnse - eff[im];
        b[im] = delmod[k][im];
        nmode[im] = ismod;
        hp[im] = hpmod[k][im];
        hn[im] = (float)ihop;
    }
}

/* ------------------------------------------------------------------------ Sporadic E and the reliability of all modes together */

/* Reset one of the spare mode slots. */
static void clearMode(int i) {
    obf[i] = 1000;
    adv[i] = 1000;
    fslos[i] = 1000;
    tloss[i] = 1000;
    abps[i] = 1000;
    eff[i] = 0;
    grlos[i] = 1000;
    rgain[i] = 0;
    tgain[i] = 0;
    hn[i] = -1;
    prob[i] = 0.001f;
    rely[i] = 0.001f;
    spro[i] = 0.001f;
    fldst[i] = -1000;
    sigpow[i] = -1000;
    sn[i] = -1000;
    hp[i] = -1;
    b[i] = -1;
    nmode[i] = 5;
    tllow[i] = 10;
    timed[i] = -1;
    tlhgh[i] = 10;
}

/* ESMOD: up to two sporadic E modes (slots 4 and 5). */
static void esmod(void) {
    int k = 1;
    for (int isIndex = 1; isIndex <= km; isIndex++)
        if (fs[k][2] - fs[isIndex][2] > 0) k = isIndex;
    float fsdead = (float)ifob[jmode][3][1];
    fsdead = fsdead / 1000;
    fsdead = MIN(fsdead, 3);
    for (int iht = 4; iht <= 5; iht++) {
        clearMode(iht);
        crel[iht] = -1000;
    }
    if (freq <= fsdead) return;
    if (fs[k][2] <= 0) return;
    float sdmax = 2 * rz * (pio2 - asinf(1 / (1 + hs[k] / rz)));
    int ihsrt = fint(gcdkm / sdmax + 1);
    int ihstp = 2;
    if (ihsrt > 2) return;
    int ih = 3;
    float ac = 677.2f * acav / (powf(freq + gyz[k], 1.98f) + 10.2f);
    for (int ihop = ihsrt; ihop <= ihstp; ihop++) {
        ih = ih + 1;
        float gp = (float)ihop;
        ghop = gcd / gp;
        float thet = 0.5f * ghop;
        float tans = sinf(thet) / (1 - cosf(thet) + hs[k] / rz);
        float psi = atanf(tans);
        float secs = 1 / cosf(psi);
        float sfvmod = freq / secs;
        float esd = fs[k][2] * secs;
        float del = pio2 - thet - psi;
        float cdel = cosf(del);
        float adel = del * r2d;
        if (adel < amind) continue;
        float path = 2 * sinf(0.5f * ghop) * (rz + hs[k]) / cdel;
        float hop = (float)ihop;
        path = hop * path;
        float sflos = 32.45f + 20 * log10f(path * freq);
        float sinp = rz * cdel / (rz + 100);
        float cosp = sqrtf(1 - sinp * sinp);
        float sabps = ac / cosp;
        float adx = 0;
        /* Below the E layer critical frequency, remove the E layer bending above the Es height. */
        if (fi[k][1] > sfvmod) adx = afe + bfe * logf(sfvmod / fi[k][1]);
        sabps = sabps + adx;
        float pros = prbmuf(freq, esd, ymuf[4], 4);
        pros = MIN(pros, 0.90f);
        float reflection = 8.9136f * powf(pros, -0.7f);
        esd = fs[k][1] * secs;
        float ps = prbmuf(freq, esd, yfot[4], 4);
        ps = MIN(ps, 0.9f);
        float refl = 8.9136f * powf(ps, -0.7f);
        esd = fs[k][3] * secs;
        ps = prbmuf(freq, esd, yhpf[4], 4);
        ps = MIN(ps, 0.9f);
        float refu = 8.9136f * powf(ps, -0.7f);
        tllow[ih] = dsl + hop * (refl - reflection);
        tlhgh[ih] = dsu + hop * (reflection - refu);
        tllow[ih] = MIN(tllow[ih], 25);
        tlhgh[ih] = MIN(tlhgh[ih], 25);
        float y = 0;
        for (int ig = 1; ig <= km; ig++) y = y + groundLoss(ig, del, freq);
        float sgrlos = y / (float)km;
        float stgain = gain(1, del, freq).rain;
        Gain receive = gain(2, del, freq);
        float srgain = receive.rain;
        eff[ih] = receive.eff;
        float xtlos = sflos + hop * (sabps + reflection + adx) + (hop - 1) * sgrlos - srgain - stgain + asm_;
        fldst[ih] = 107.2f + pwrdb(freq) + 20 * log10f(freq) - xtlos - srgain;
        sigpow[ih] = pwrdb(freq) - xtlos;
        pros = prbmuf(freq, ymuf[4], ymuf[4], 4);
        obf[ih] = 8.9136f * powf(pros, -0.7f);
        adv[ih] = 0;
        fslos[ih] = sflos;
        tloss[ih] = xtlos;
        abps[ih] = ac / cosp + adx;
        grlos[ih] = sgrlos;
        rgain[ih] = srgain;
        tgain[ih] = stgain;
        hn[ih] = hop;
        sn[ih] = sigpow[ih] - rcnse - eff[ih];
        hp[ih] = hs[k];
        b[ih] = adel;
        nmode[ih] = 4;
        prob[ih] = powf(pros, (float)ihop);
        timed[ih] = path / vofl;
    }
}

/* ESREG: the mixed Es-F mode. VOACAP presets the slots and returns
 * without computing one, and so does this. */
static void esreg(void) {
    for (int im = 6; im <= 7; im++) {
        clearMode(im);
        crel[im] = 1000;
    }
}

/* RELBIL: reliability of each mode, the most reliable mode, the
 * combined signal from all modes and the reliability of the sum. */
static void relbil(int ifx) {
    static const float tme[] = {0.0f, 0.1257f, 0.2533f, 0.3853f, 0.5244f, 0.6745f, 0.8416f, 1.0364f, 1.2815f, 1.6449f};
    float xeps = 0.05f;
    int inum = nmmod;
    if (inum <= 0) return;
    float du2 = du * du;
    float dl2 = dl * dl;
    for (int im = 1; im <= inum; im++) {
        if (zhp[im] <= 70) {
            zcrel[im] = 0.001f;
            zrely[im] = 0.001f;
        } else {
            dslf = ztllow[im];
            dsuf = ztlhgh[im];
            d10r = sqrtf(du2 + dslf * dslf);
            d50r = zsn[im];
            d90r = sqrtf(dl2 + dsuf * dsuf);
            float z = rsn - d50r;
            z = z <= 0 ? z / (d10r / 1.28f) : z / (d90r / 1.28f);
            zrely[im] = 1 - fnorml(z);
            zcrel[im] = 1000;
        }
    }
    /* Most reliable mode. */
    int irmax = 1;
    if (inum >= 2) {
        for (int im = 2; im <= inum; im++)
            if (zrely[im] > zrely[irmax]) irmax = im;
    }
    int ir = irmax;
    float xrel = zrely[ir];
    float xhn = zhn[ir];
    float xsn = zsn[ir];
    for (int im = 1; im <= inum; im++) {
        if (im == irmax) continue;
        /* Reliability first, but when close prefer fewer hops, then the better median SNR. */
        if (xrel < 0.00000001f) xrel = 0.00000001f;
        float reltest = ABS(zrely[im] - xrel);
        if (reltest >= xeps) continue;
        bool better = false;
        if (ABS(xhn - zhn[im]) <= xeps) {
            if (xsn < zsn[im]) better = true;
        } else if (xhn > zhn[im]) {
            better = true;
        }
        if (better) {
            ir = im;
            xhn = zhn[im];
            xsn = zsn[im];
            xrel = zrely[im];
        }
    }
    nrel = ir;
    int isLayer = iznmode[ir];
    if (inum == 1) {
        reliab[ifx] = zrely[ir];
        dblosl[ifx] = ztllow[ir];
        dblosu[ifx] = ztlhgh[ir];
        dbu[ifx] = zfldst[ir];
        sndb[ifx] = zsn[ir];
        dbw[ifx] = zsigpow[ir];
    } else {
        /* Add the signals with random phase: sum the powers in watts. */
        float xdslw = 0, xsigs = 0, xdsup = 0, xfld = 0;
        float dxsigs = -1000, dxfld = -1000, dxdslw = -1000, dxdsup = -1000;
        for (int iv = 1; iv <= inum; iv++) {
            dxsigs = MAX(dxsigs, zsigpow[iv]);
            dxfld = MAX(dxfld, zfldst[iv]);
            dxdslw = MAX(dxdslw, zsigpow[iv] - ztllow[iv]);
            dxdsup = MAX(dxdsup, zsigpow[iv] + ztlhgh[iv]);
        }
        for (int im = 1; im <= inum; im++) {
            float zexp = 0.1f * (zsigpow[im] - ztllow[im] - dxdslw);
            if (zexp > -10) xdslw = xdslw + powf(10, zexp);
            zexp = 0.1f * (zsigpow[im] - dxsigs);
            if (zexp > -10) xsigs = xsigs + powf(10, zexp);
            zexp = 0.1f * (zsigpow[im] + ztlhgh[im] - dxdsup);
            if (zexp > -10) xdsup = xdsup + powf(10, zexp);
            zexp = 0.1f * (zfldst[im] - dxfld);
            if (zexp > -10) xfld = xfld + powf(10, zexp);
        }
        float sigmed = -500;
        if (xsigs > 0) sigmed = dxsigs + 10 * log10f(xsigs);
        dblosl[ifx] = xdslw > 0 ? ABS(sigmed - 10 * log10f(xdslw) - dxdslw) : 0;
        if (dblosl[ifx] < 0.2f) dblosl[ifx] = 0.2f;
        if (dblosl[ifx] > 30) dblosl[ifx] = 30;
        dblosu[ifx] = xdsup > 0 ? ABS(dxdsup + 10 * log10f(xdsup) - sigmed) : 0;
        if (dblosu[ifx] < 0.2f) dblosu[ifx] = 0.2f;
        if (dblosu[ifx] > 30) dblosu[ifx] = 30;
        dbw[ifx] = sigmed;
        float delsig = sigmed - zsigpow[ir];
        dbu[ifx] = xfld > 0 ? dxfld + 10 * log10f(xfld) : -500;
        sndb[ifx] = zsn[ir] + delsig;
        /* Reliability of the sum of the modes. */
        d10r = sqrtf(du2 + dblosl[ifx] * dblosl[ifx]);
        d50r = sndb[ifx];
        d90r = sqrtf(dl2 + dblosu[ifx] * dblosu[ifx]);
        if (d10r < 0.2f) d10r = 0.2f;
        if (d90r > 30) d90r = 30;
        float z = rsn - d50r;
        z = z <= 0 ? z / (d10r / 1.28f) : z / (d90r / 1.28f);
        reliab[ifx] = 1 - fnorml(z);
    }
    gaint[ifx] = ztgain[ir];
    gainr[ifx] = zrgain[ir];
    snrlw[ifx] = d10r;
    snrup[ifx] = d90r;
    angle[ifx] = zb[ir];
    vhigh[ifx] = zhp[ir];
    delay[ifx] = ztimed[ir];
    /* The signal powers were summed, so the transmission loss follows from the sum. */
    dblos[ifx] = pwrdb(freq) - dbw[ifx];
    cprob[ifx] = zprob[ir];
    mode[ifx] = isLayer;
    nhp[ifx] = fint(zhn[ir]);
    xnynois[ifx] = rcnse;
    rneff[ifx] = zeff[ir];
    /* Power gain needed for the required reliability. */
    int itm = ABS(lufp - 50) / 5 + 1;
    itm = MIN(itm, 10);
    float tmx = tme[itm - 1] / tme[8];
    if (lufp < 50) {
        snpr[ifx] = -(d50r + tmx * d90r) + rsn;
    } else {
        snpr[ifx] = -(d50r - tmx * d10r) + rsn;
    }
    snxx[ifx] = rsn - snpr[ifx];
}

/* ------------------------------------------------------------------------ The long path model */

/* SETTXR: losses and antenna gain for every ray at the transmitter and receiver ends. */
static void settxr(void) {
    for (int jj = 1; jj <= 2; jj++) {
        int k = itxrcp[jj];
        float dend = MIN(4000, gcdkm);
        for (int i = 1; i <= 45; i++) {
            gml[k][i] = -999;
            fhp[k][i] = 999;
        }
        bool found = false;
        for (int i = 1; i <= 45; i++) {
            if (hpflx[k][i] - 70 < 0) break;
            float xhpm = dend / gdflx[k][i];
            if (xhpm - 0.9f < 0) continue;
            if (delfx[k][i] - amind < 0) continue;
            found = true;
            break;
        }
        if (!found) {
            /* The layer was penetrated: include the over-the-MUF mode. */
            int im = modmuf;
            delfx[k][1] = delmuf[im];
            hpflx[k][1] = hpmuf[im];
            htflx[k][1] = htmuf[im];
            fvflx[k][1] = fvmuf[im];
            afflx[k][1] = afmuf[im];
            float xhop = (float)nhopmf[im];
            gdflx[k][1] = gcdkm / xhop;
            imode[k][1] = modmuf;
        }
        float bc = powf(freq + gyz[k], 1.98f);
        float ac = 677.2f * abiy[k];
        for (int i = 1; i <= 45; i++) {
            tgainx[k][i] = -10;
            andvx[k][i] = 1000;
            advx[k][i] = 1000;
            grlosx[k][i] = 0;
            if (hpflx[k][i] < 70) continue;
            if (delfx[k][i] < amind) continue;
            float del = delfx[k][i] * d2r;
            float cdel = cosf(del);
            if (!(fi[k][1] < fvflx[k][i])) {
                /* D-E layer modes. */
                float xnsq;
                if (htloss <= htflx[k][i]) {
                    xnsq = 10.2f;
                } else {
                    float hnux = 61 + 3 * (htflx[k][i] - 70) / 18;
                    xnsq = xnuz * expf(-2 * (hnux - 60) / hnu);
                }
                float heff = MIN(100, htflx[k][i]);
                float sinp = rz * cdel / (rz + heff);
                float secp = 1 / sqrtf(1 - sinp * sinp);
                andvx[k][i] = secp * ac / (bc + xnsq);
                float xv = MAX(fvflx[k][i] / fi[k][1], xve);
                float adx = afe + bfe * logf(xv);
                sinp = rz * cdel / (rz + hpflx[k][i]);
                secp = 1 / sqrtf(1 - sinp * sinp);
                advx[k][i] = secp * afflx[k][i] * (powf(fvflx[k][i] + gyz[k], 1.98f) + xnsq) / (bc + xnsq) + adx;
                aofx[k][i] = 0;
            } else {
                /* F layer modes. */
                float xnsq = 10.2f;
                float sinp = rz * cdel / (rz + 100);
                float secp = 1 / sqrtf(1 - sinp * sinp);
                andvx[k][i] = secp * ac / (bc + xnsq);
                sinp = rz * cdel / (rz + hpflx[k][i]);
                secp = 1 / sqrtf(1 - sinp * sinp);
                advx[k][i] = secp * afflx[k][i] * (powf(fvflx[k][i] + gyz[k], 1.98f) + xnsq) / (bc + xnsq);
                aofx[k][i] = 0;
                if (fs[k][2] > 0) {
                    float fsdead = (float)ifob[k][3][1];
                    fsdead = fsdead / 1000;
                    float fmhz = MAX(freq, fsdead);
                    float sins = rz * cdel / (rz + hs[k]);
                    float secs = 1 / sqrtf(1 - sins * sins);
                    float esd = fs[k][2] * secs;
                    float pValue = prbmuf(fmhz, esd, ymuf[4], 4);
                    pValue = MAX(0.1f, pValue);
                    pValue = MIN(0.9f, pValue);
                    aofx[k][i] = -10 * log10f(1 - pValue);
                }
            }
            float y = 0;
            for (int ig = 1; ig <= km; ig++) y = y + groundLoss(ig, del, freq);
            grlosx[k][i] = y / (float)km;
            Gain antenna = gain(jj, del, freq);
            tgainx[k][i] = antenna.rain;
            if (jj == 2) efflp[i] = antenna.eff;
            float sphet = rz * cdel / (rz + htflx[k][i]);
            float cphet = 1 - sphet * sphet;
            cphet = MAX(0.00000001f, cphet);
            cphet = sqrtf(cphet);
            int isLayer = modmuf;
            float pros = prbmuf(freq, ymuf[isLayer], ymuf[isLayer], isLayer);
            /* Over-the-MUF loss, median. */
            float xls = -10 * log10f(pros) / cphet;
            andvx[k][i] = andvx[k][i] + xls;
            zprob[jj] = pros;
        }
    }
}

/* GMLOSS: gain minus loss for each ray at both ends. */
static void gmloss(void) {
    for (int im = 1; im <= 7; im++) {
        obf[im] = 1000;
        adv[im] = 1000;
        fslos[im] = 1000;
        tloss[im] = 1000;
        abps[im] = 1000;
        eff[im] = 0;
        grlos[im] = 1000;
        rgain[im] = 0;
        tgain[im] = 0;
        hn[im] = -1;
        prob[im] = 0.001f;
        crel[im] = 0.001f;
        rely[im] = 0.001f;
        spro[im] = 0.001f;
        fldst[im] = -1000;
        sigpow[im] = -1000;
        sn[im] = -1000;
        timed[im] = -1;
        hp[im] = -1;
        b[im] = -1;
        nmode[im] = 5;
    }
    settxr();
    for (int jj = 1; jj <= 2; jj++) {
        int k = itxrcp[jj];
        if (iaftxr[k] < 1) continue;
        for (int i = 1; i <= iaftxr[k]; i++)
            if (hpflx[k][i] - 70 >= 0 && delfx[k][i] - amind >= 0) txrgml[jj][i] = tgainx[k][i] - (andvx[k][i] + advx[k][i]);
    }
}

/* SELTXR: choose the best take-off ray at each end. */
static void seltxr(void) {
    for (int jj = 1; jj <= 2; jj++) {
        int k = itxrcp[jj];
        float dend = MIN(gcdkm, 4000);
        ltxrgm[jj] = 1;
        /* Find the first good mode. */
        float xhpm = dend / gdflx[k][ltxrgm[jj]];
        int ihopFirst = fint(xhpm);
        bool abandoned = false;
        if (xhpm - 0.9f < 0) {
            while (true) {
                ltxrgm[jj] = ltxrgm[jj] + 1;
                if (ltxrgm[jj] > 45 || hpflx[k][ltxrgm[jj]] <= 70 || ltxrgm[jj] - iaftxr[k] > 0) {
                    ltxrgm[jj] = ltxrgm[jj] - 1;
                    abandoned = true;
                    break;
                }
                if (delfx[k][ltxrgm[jj]] - amind >= 0) break;
            }
        }
        if (abandoned) continue;
        float hopx = (float)ihopFirst;
        float yhpm = xhpm - hopx;
        if (yhpm - 0.5f > 0) yhpm = 1 - yhpm;
        float gmax = tgainx[k][ltxrgm[jj]] - xhpm * (andvx[k][ltxrgm[jj]] + advx[k][ltxrgm[jj]]);
        float delmax = ABS(delfx[k][ltxrgm[jj]] - delopt);
        int ls = ltxrgm[jj];
        if (ls > iaftxr[k]) continue;
        for (int i = ls; i <= iaftxr[k]; i++) {
            if (hpflx[k][i] - 70 <= 0) continue;
            float xhop = dend / gdflx[k][i];
            int ihop = fint(xhop);
            if (xhop - 0.9f < 0) continue;
            float yhop = xhop - (float)ihop;
            if (yhop - 0.5f > 0) yhop = 1 - yhop;
            float gnow = tgainx[k][i] - xhop * (andvx[k][i] + advx[k][i]);
            gml[k][i] = gnow;
            fhp[k][i] = yhop;
            float delnow = ABS(delfx[k][i] - delopt);
            bool select = false;
            if (ABS(gnow - gmax) - gmin <= 0) {
                /* Close in gain minus loss: prefer a whole number of hops, then the best take-off angle. */
                if (ABS(yhop - yhpm) - ymin <= 0) {
                    select = delnow - delmax < 0;
                } else {
                    select = yhop - yhpm < 0;
                }
            } else {
                select = gnow - gmax > 0;
            }
            if (select) {
                ltxrgm[jj] = i;
                xhpm = xhop;
                gmax = gnow;
                delmax = delnow;
                yhpm = yhop;
            }
        }
    }
}

/* CONVH: geometrical convergence factor and total group path. */
static Convergence convh(float gd, float phe, float del, float hp, float ray) {
    float denom = MAX(ABS(sinf(gd)), 0.000001f);
    float psi = pio2 - del - phe;
    float gm = gd - 2 * psi;
    gm = MAX(gm, 0.001f);
    float ptot = 2 * ray + (rz + hp) * gm;
    float smallc = (ptot / rz) * cosf(del) / denom;
    float ch = 10 * log10f(smallc);
    ch = MIN(ch, 15);
    return (Convergence){ch, ptot};
}

/* GETTOP: the distance that supports modes travelling above the E layer. */
static float gettop(float dikm) {
    float fpe[4] = {0};
    float del = delopt * d2r;
    float rcosd = rz * cosf(del);
    for (int jf = 1; jf <= 3; jf++) {
        float ht = hi[jf][1];
        float fv = fi[jf][1];
        float sphe = rcosd / (rz + ht);
        sphe = sphe * sphe;
        sphe = MIN(sphe, 0.9999f);
        fpe[jf] = fv / sqrtf(1 - sphe);
    }
    float fp1 = MAX(fpe[1], fpe[3]);
    float fp2 = fpe[2];
    float fp3 = MIN(fpe[1], fpe[3]);
    if (fp1 - fp2 >= 0) return 0;
    if (freq - fp2 - 0.001f >= 0) return 0;
    if (freq - fp1 + 0.001f <= 0) return 0;
    float gmkm = 0.5f * dikm * (fp2 - freq) * (1 / (fp2 - fp1) + 1 / (fp2 - fp3));
    if (gmkm - 1000 <= 0) return 0;
    if (dikm - gmkm - 1000 <= 0) return 0;
    return gmkm;
}

/* TABS (`absorbing` false) and BABS (`absorbing` true): loss per
 * kilometre for the parts of the path that miss or pass through the
 * absorbing region. */
static float pathAbsorption(float del, float hp, float distance, bool absorbing) {
    if (distance <= 0) return 1000;
    if (absorbing ? hp - 70 < 0 : hp - 70 <= 0) return 1000;
    float af = absorbing ? acav : 0.1f;
    float abValue = 10.2f + powf(freq + gyz[3], 1.98f);
    af = 677.2f * af / abValue;
    float rcosd = rz * cosf(del);
    float sphe = rcosd / (rz + hp);
    float phe = atanf(sphe / sqrtf(1 - sphe * sphe));
    float psi = pio2 - phe - del;
    float xmhop = 0.5f * distance / psi;
    sphe = rcosd / (rz + 100);
    float scphe = 1 / sqrtf(1 - sphe * sphe);
    float port = xmhop * scphe / (distance * rz);
    return af * port;
}

/* Signal deciles from the MUF distribution at one end. */
static Deciles deciles(int isLayer) {
    float pValue = prbmuf(freq, ymuf[isLayer], ymuf[isLayer], isLayer);
    float zlmuf = -10 * log10f(pValue);
    pValue = prbmuf(freq, yfot[isLayer], yfot[isLayer], isLayer);
    float zlfot = -10 * log10f(pValue);
    pValue = prbmuf(freq, yhpf[isLayer], yhpf[isLayer], isLayer);
    float zlhpf = -10 * log10f(pValue);
    float cpr = fvmuf[isLayer] / ymuf[isLayer];
    return (Deciles){(zlfot - zlmuf) / cpr, (zlmuf - zlhpf) / cpr};
}

/* LNGPAT: put the long-path mode together from the two ends. */
static void lngpat(void) {
    if (ltxrgm[1] <= 0 || ltxrgm[2] <= 0) return;
    int l1 = ltxrgm[1];
    int l2 = ltxrgm[2];
    int k2 = itxrcp[2];
    float del = 0.5f * d2r * (delfx[1][l1] + delfx[k2][l2]);
    float hpx = 0.5f * (hpflx[1][l1] + hpflx[k2][l2]);
    float rcosd = rz * cosf(del);
    float sphe = rcosd / (rz + hpx);
    float phe = atanf(sphe / sqrtf(1 - sphe * sphe));
    float dt = 0.5f * gdflx[1][l1] / rz;
    float dr = 0.5f * gdflx[k2][l2] / rz;
    float ray = rz * cosf(phe + del) / sphe;
    Convergence convergence = convh(gcd, phe, del, hpx, ray);
    float ptot = convergence.ptot;
    float free = 36.58f + 20 * log10f(0.6214f * ptot * freq) - convergence.ch;
    /* Distance travelled in the ionosphere. */
    float di = gcd - dt - dr;
    float dikm = di * rz;
    float dm = 0, am = 0, af = 0, df = 0;
    if (!(dikm <= -1)) {
        float gmkm = gettop(dikm);
        dm = gmkm / rz;
        df = di - dm;
        df = MAX(df, 0);
        am = pathAbsorption(del, hpx, dm, false);
        af = pathAbsorption(del, hpx, df, true);
    }
    float xlm = am * dm * rz;
    float xlf = af * df * rz;
    float xlt = (andvx[1][l1] + advx[1][l1]) / 2;
    float xlr = (andvx[k2][l2] + advx[k2][l2]) / 2;
    float gloss = 0.5f * (grlosx[1][l1] + grlosx[k2][l2]);
    float fhop = df / (dr + dt);
    fhop = MAX(fhop, 1);
    nmmod = 1;
    float tlosl = free + xlt + xlm + xlf + xlr + (fhop - 1) * gloss + asm_ - tgainx[k2][l2] - tgainx[1][l1];
    zgrlos[1] = gloss;
    zhn[1] = 0.5f * gcd / (dr + dt);
    zhn[1] = MAX(1.0f, zhn[1]);
    zhp[1] = hpx;
    zrgain[1] = tgainx[k2][l2];
    ztgain[1] = tgainx[1][l1];
    zeff[1] = efflp[l2];
    ztimed[1] = ptot / vofl;
    ztloss[1] = tlosl;
    zb[1] = delfx[1][l1];
    zb[2] = delfx[k2][l2];
    iznmode[1] = imode[1][l1];
    iznmode[2] = imode[k2][l2];
    zfslos[1] = free;
    zadv[1] = (advx[1][l1] + advx[k2][l2]) * 0.5f;
    zabps[1] = (andvx[1][l1] + andvx[k2][l2]) * 0.5f;
    zobf[1] = (aofx[1][l1] + aofx[k2][l2]) * 0.5f;
    zsigpow[1] = pwrdb(freq) - tlosl;
    zfldst[1] = 107.2f + pwrdb(freq) + 20 * log10f(freq) - tlosl - zrgain[1];
    zsn[1] = zsigpow[1] - rcnse - zeff[1];
    Deciles first = deciles(iznmode[1]);
    dslf = first.low;
    dsuf = first.high;
    if (iznmode[1] != iznmode[2]) {
        Deciles second = deciles(iznmode[2]);
        dsuf = 0.5f * (second.high + first.high);
        dslf = 0.5f * (second.low + first.low);
    }
    ztllow[1] = dsl + zhn[1] * dslf;
    ztlhgh[1] = dsu + zhn[1] * dsuf;
    ztllow[1] = MIN(ztllow[1], 25);
    ztlhgh[1] = MIN(ztlhgh[1], 25);
    zprob[1] = MIN(zprob[1], zprob[2]);
}

/* ------------------------------------------------------------------------ The performance of every frequency at one hour */

/* Electron density profile, ionogram, reflectrix and deviative loss for control point `k`. */
static void prepare(int k) {
    lecden(k);
    genion(k);
    fobby(k);
    alosfv(k);
}

/* The short-path model for the current frequency. */
static void shortPath(int k, int ihmin) {
    findf(k);
    int ihsrt, ihstp;
    if (dmaxkm[k] <= 0) {
        /* Only one over-the-MUF mode. */
        ihsrt = ihmin;
        ihstp = ihmin;
    } else {
        /* Up to three hop counts. */
        ihsrt = fint(gcdkm / dmaxkm[k] + 1);
        int ihmax = fint(gcdkm / dskpkm[k]);
        if (ihsrt < ihmin) ihsrt = ihmin;
        if (ihmax < ihsrt) ihmax = ihsrt;
        ihstp = MIN(ihmax, ihsrt + 2);
        if (ihsrt > ihmin) ihsrt = MAX(ihmin, ihstp - 2);
    }
    if (ihsrt <= ihstp) {
        for (int ihop = ihsrt; ihop <= ihstp; ihop++) {
            ghop = gcd / (float)ihop;
            fdist(k);
            inmuf(ihop);
            allmodes(100);
        }
    }
    esmod();
    esreg();
    allmodes(2);
}

/* The long-path model for the current frequency. */
static void longPath(void) {
    findf(itxrcp[1]);
    findf(itxrcp[2]);
    gmloss();
    seltxr();
    lngpat();
}

/* LUFFY, as VOACAP runs it for method 30. */
static void performance(void) { {
        int ipflag = gcdkm >= gcdlng ? 200 : 100;
        if (gcdkm >= gcdlng) mspec = 0;
        selmod();
        anois1();

        /* Results of the short (1) and long (2) passes, kept for smoothing. */
        float yangle[3][14] = {{0}};
        float ycprob[3][14] = {{0}};
        float ydblos[3][14] = {{0}};
        float ydblosl[3][14] = {{0}};
        float ydblosu[3][14] = {{0}};
        float ydelay[3][14] = {{0}};
        float ydbw[3][14] = {{0}};
        float yvhigh[3][14] = {{0}};
        float xdbu[3][14] = {{0}};
        float xreliab[3][14] = {{0}};
        float xsndb[3][14] = {{0}};
        float xsnpr[3][14] = {{0}};
        float xsnrlw[3][14] = {{0}};
        float xsnrup[3][14] = {{0}};
        float ytgain[3][14] = {{0}};
        float yrgain[3][14] = {{0}};
        int inhp[3][14] = {{0}};
        int ymode[3][14] = {{0}};
        float zdu[14] = {0};
        float zdl[14] = {0};
        float zangler[14] = {0};
        int inmode[14] = {0};
        int zmoder[14] = {0};

        while (true) {
            ipfg = ipflag;
            int k;
            if (ipfg == 100) {
                k = jmode;
                prepare(k);
            } else {
                k = 1;
                itxrcp[1] = 1;
                if (!(mspec == 121 && jmode == k)) prepare(k);
                k = kfx;
                itxrcp[2] = kfx;
                if (!(mspec == 121 && jmode == k)) {
                    if (kfx == 1) {
                        itxrcp[2] = 2;
                    } else {
                        prepare(k);
                    }
                }
            }
            setlng();
            sigdis();
            int ihmin = nhopmf[1];
            if (nhopmf[2] > 0 && nhopmf[2] < ihmin) ihmin = nhopmf[2];
            if (nhopmf[3] < ihmin) ihmin = nhopmf[3];
            char model = ipfg == 100 ? 'S' : 'L';
            for (int ifx = 1; ifx <= 12; ifx++) {
                mdl[ifx] = ' ';
                nhp[ifx] = -1;
                sprob[ifx] = 0;
                probmp[ifx] = 0;
                if (frel[ifx] <= 0) continue;
                mdl[ifx] = model;
                freq = frel[ifx];
                allmodes(0);
                genois();
                if (ipfg == 100) {
                    shortPath(k, ihmin);
                } else {
                    longPath();
                }
                genois();
                relbil(ifx);
                if (ipfg != 100) {
                    moder[ifx] = iznmode[2];
                    angler[ifx] = zb[2];
                }
                if (mspec == 121) {
                    int idx = (ipflag + 1) / 100;
                    yangle[idx][ifx] = angle[ifx];
                    ycprob[idx][ifx] = cprob[ifx];
                    ydblos[idx][ifx] = dblos[ifx];
                    ydblosl[idx][ifx] = dblosl[ifx];
                    ydblosu[idx][ifx] = dblosu[ifx];
                    ydelay[idx][ifx] = delay[ifx];
                    ydbw[idx][ifx] = dbw[ifx];
                    inhp[idx][ifx] = nhp[ifx];
                    yvhigh[idx][ifx] = vhigh[ifx];
                    ymode[idx][ifx] = mode[ifx];
                    xdbu[idx][ifx] = dbu[ifx];
                    xreliab[idx][ifx] = reliab[ifx];
                    xsndb[idx][ifx] = sndb[ifx];
                    xsnpr[idx][ifx] = snpr[ifx];
                    xsnrlw[idx][ifx] = snrlw[ifx];
                    xsnrup[idx][ifx] = snrup[ifx];
                    ytgain[idx][ifx] = ztgain[1];
                    yrgain[idx][ifx] = zrgain[1];
                    if (ipflag == 200) {
                        zdu[ifx] = du;
                        zdl[ifx] = dl;
                        inmode[ifx] = iznmode[1];
                        zangler[ifx] = angler[ifx];
                        zmoder[ifx] = moder[ifx];
                    }
                }
            }
            /* Both models are needed only from 7000 to 10000 km. */
            if (mspec != 121 || gcdkm < 7000 || gcdkm > 10000) return;
            if (ipflag == 100) {
                ipflag = 200;
                continue;
            }
            break;
        }

        /* Long path / short path smoothing, from the VOA memo of 15 January 1991. */
        for (int i = 1; i <= 12; i++) {
            mdl[i] = ' ';
            freq = frel[i];
            if (freq <= 0) continue;
            float slpld = ydbw[2][i] - ABS(ydblosl[2][i]);
            float sspld = ydbw[1][i] - ABS(ydblosl[1][i]);
            float delpow = slpld - sspld;
            int idx;
            if (delpow < 0) {
                /* The short path is stronger. */
                idx = 1;
                mdl[i] = 'S';
                moder[i] = ymode[1][i];
                angler[i] = yangle[1][i];
                gaint[i] = ytgain[1][i];
                gainr[i] = yrgain[1][i];
                snxx[i] = rsn - xsnpr[1][i];
            } else {
                idx = 2;
                mdl[i] = 'L';
                moder[i] = zmoder[i];
                angler[i] = zangler[i];
                du = zdu[i];
                dl = zdl[i];
                zb[1] = yangle[2][i];
                ztllow[1] = ydblosl[2][i];
                ztlhgh[1] = ydblosu[2][i];
                ztimed[1] = ydelay[2][i];
                zhn[1] = (float)inhp[2][i];
                zhp[1] = yvhigh[2][i];
                zprob[1] = ycprob[2][i];
                iznmode[1] = inmode[i];
                ztgain[1] = ytgain[2][i];
                zrgain[1] = yrgain[2][i];
                zeff[1] = rneff[i];
            }
            mode[i] = ymode[idx][i];
            angle[i] = yangle[idx][i];
            cprob[i] = ycprob[idx][i];
            dblos[i] = ydblos[idx][i];
            dblosl[i] = ydblosl[idx][i];
            dblosu[i] = ydblosu[idx][i];
            delay[i] = ydelay[idx][i];
            dbw[i] = ydbw[idx][i];
            nhp[i] = inhp[idx][i];
            rcnse = xnynois[i];
            vhigh[i] = yvhigh[idx][i];
            dbu[i] = xdbu[idx][i];
            reliab[i] = xreliab[idx][i];
            sndb[i] = xsndb[idx][i];
            snpr[i] = xsnpr[idx][i];
            snrlw[i] = xsnrlw[idx][i];
            snrup[i] = xsnrup[idx][i];
            if (delpow >= 0 && gcdkm < 10000) {
                mdl[i] = 'M';
                float disint = (gcdkm - 7000) / 3000;
                float delx = delpow > 375 ? powf(10, 37.5f) : powf(10, delpow / 10);
                float smooth = sspld + 10 * log10f(disint * (delx - 1) + 1);
                zsigpow[1] = smooth + ztllow[1];
                ztloss[1] = pwrdb(freq) - zsigpow[1];
                zsn[1] = zsigpow[1] - rcnse - zeff[1];
                zfldst[1] = 107.2f + pwrdb(freq) + 20 * log10f(freq) - ztloss[1] - zrgain[1];
                nmmod = 1;
                genois();
                relbil(i);
            }
        }
    }
}

static void luffy(void) {
    int saved = mspec;
    performance();
    mspec = saved;
}

/* ------------------------------------------------------------------------ one circuit */

/* Before the first prediction: what VOACAP starts with. */
static void start(void) {
    for (int k = 1; k <= 5; k++) {
        fi[k][3] = 0.2f;
        hi[k][1] = 110;
        hi[k][3] = 300;
        yi[k][1] = 20;
        yi[k][3] = 100;
    }
}

/* Longitudes east. The long way round when npsl is 1. */
static void circuit(double txLat, double txLon, double rxLat, double rxLon) {
    tlatd = (float)txLat;
    tlongd = (float)txLon;
    rlatd = (float)rxLat;
    rlongd = (float)rxLon;
    geom();
    sang();
}

/* An hour UTC, above 0 and at most 24, for the frequencies in frel. ``muf``: that of the circuit goes along as the twelfth, as in VOACAP. */
static void predict(float hour, bool muf) {
    geotim(hour);
    virtim();
    timvar();
    f2var();
    esind();
    ionset();
    curmuf();
    frel[12] = muf ? allmuf[it] : 0;
    luffy();
}

/* ------------------------------------------------------------------------ the antennas
 * In dBi over real ground. The dipole and the vertical are VOACAP's own (types 23 and 22, IONGAIN); it has no front-to-back and no loops, so
 * the direction of a beam and the loops are approximations of ShackAssistant. Angles in degrees; "off" is the one between the path and the
 * direction the antenna radiates to. */

typedef struct { float dielectric, conductivity; } Ground;
enum { LOWEST = -30 };

static float decibel(float power) { return 10 * log10f(MAX(power, 0.00001f)); }
/* Straight up every direction is the same one: VOACAP lets the gain run to that with this. */
static float overhead(float delta) { float s = sinf(delta); return s * s * s * s; }

/* What the ground gives back at one frequency and elevation: sizes and phases, vertical and horizontal polarisation. */
typedef struct { float cv, psiv, ch, psih, sin, cos; } Bounce;

static Bounce bounce(Ground g, float delta, float mhz) {
    Bounce o;
    float er = g.dielectric, x = 18000 * g.conductivity / mhz;
    float t = o.cos = cosf(delta), q = o.sin = sinf(delta), r = q * q, s = r * r, ert = er - t * t;
    float rho = sqrtf(ert * ert + x * x), rho12 = sqrtf(rho), alpha = -atanf(x / ert);
    float u = er * er + x * x, v = sqrtf(u), asxv = asinf(x / v);
    float cv = sqrtf(rho * rho + u * u * s - 2 * rho * u * r * cosf(alpha + 2 * asxv)) / (rho + u * r + 2 * rho12 * v * q * cosf(alpha * 0.5f + asxv));
    float a = 2 * rho12 * q * v * sinf(alpha * 0.5f + asxv), d = rho - u * r;
    o.psiv = d < 0 ? atanf(a / d) + 3.141593f : d == 0 ? (a < 0 ? -1.570796f : a == 0 ? 0 : 1.570796f) : atanf(a / d);
    o.psih = atanf(2 * rho12 * q * sinf(alpha * 0.5f) / (rho - r));
    o.ch = sqrtf(rho * rho + s - 2 * rho * r * cosf(alpha)) / (rho + r + 2 * rho12 * q * cosf(alpha * 0.5f));
    o.cv = fabsf(cv - o.ch) <= 0.001f ? o.ch : cv;
    return o;
}

/* The direct wave and the one off the ground together, power, 1 = without ground. ``phase``: the way up and down, radians. */
static float vertically(Bounce o, float phase) { return o.cv * o.cv + 1 - 2 * o.cv * cosf(o.psiv - phase); }
static float horizontally(Bounce o, float phase) { return o.ch * o.ch + 1 - 2 * o.ch * cosf(o.psih - phase); }
static float turned(Bounce o, float phase) { return o.ch * o.ch + 1 + 2 * o.ch * cosf(o.psih - phase); }

/* CISI: the cosine and sine integrals. */
static void cisi(float x, float *ci, float *si) {
    if (x < 1) {
        float sq = x * x, term = -sq / 4, n = 4;
        *ci = 0.5772156649f + logf(x);
        do { *ci += term; term = -term * sq * (n - 2) / ((n - 1) * n * n); n += 2; } while (fabsf(term) > 0.00005f);
        *si = 0;
        term = x;
        n = 3;
        do { *si += term; term = -term * sq * (n - 2) / ((n - 1) * n * n); n += 2; } while (fabsf(term) > 0.00005f);
        return;
    }
    float x2 = x * x, t = cosf(x), s = sinf(x);
    float g = ((((x2 + 48.196927f) * x2 + 482.485984f) * x2 + 1114.978885f) * x2 + 449.690326f) * x2;
    g = ((((x2 + 42.252855f) * x2 + 302.757865f) * x2 + 352.018498f) * x2 + 21.821899f) / g;
    float f = ((((x2 + 40.021433f) * x2 + 322.624911f) * x2 + 570.236280f) * x2 + 157.105423f) * x;
    f = ((((x2 + 38.027264f) * x2 + 265.187033f) * x2 + 335.677320f) * x2 + 38.102495f) / f;
    *ci = f * s - g * t;
    *si = 1.5708f - f * t - g * s;
}

/* A dipole at one frequency. Length and height in metres, or in wavelengths when negative. */
typedef struct { float mhz, fac, hwave, resistance, extra, up; Ground ground; } Dipole;

static float dipole_raw(const Dipole *d, float off, float delta) {
    if (delta <= 0) return LOWEST;
    Bounce o = bounce(d->ground, delta, d->mhz);
    float reta = off * 0.017453293f, sb = sinf(reta), cb = cosf(reta), t = o.cos, q = o.sin, phase = 2 * d->hwave * q;
    float shape = (cosf(d->fac * sb * t) - cosf(d->fac)) / (1 - sb * sb * t * t);
    return MAX(decibel(120 / d->resistance * shape * shape * (vertically(o, phase) * sb * sb * q * q + horizontally(o, phase) * cb * cb)) + d->extra, (float)LOWEST);
}

static Dipole dipole(float mhz, float length, float height, Ground ground, float extra) {
    float wave = 299.7925f / mhz, ci4, si4, ci2, si2;
    Dipole d = {.mhz = mhz, .ground = ground, .extra = extra};
    d.fac = length < 0 ? 3.1416f * -length : 3.1416f * length / wave;
    d.hwave = height > 0 ? 6.2832f * height / wave : 6.2832f * -height;
    cisi(d.fac * 4, &ci4, &si4);
    cisi(d.fac * 2, &ci2, &si2);
    float g = 1 / tanf(d.fac), cin1 = 0.577f + logf(2 * d.fac) - ci2, cin2 = 0.577f + logf(4 * d.fac) - ci4;
    d.resistance = 30 * ((1 - g * g) * cin2 + 4 * g * g * cin1 + 2 * g * (si4 - 2 * si2));
    d.up = dipole_raw(&d, 0, 1.570796f);
    return d;
}

static float dipole_gain(const Dipole *d, float off, float delta) {
    float m = overhead(delta);
    return d->up * m + dipole_raw(d, off, delta) * (1 - m);
}

/* What a beam loses at an angle off its front, on top of the dipole in it: from nothing in front to the front-to-back behind.
 * How wide the front is follows from the gain, by a rule of thumb. */
static float beam_part(float k, float a, float back) { return 1 - expf(-k * a * a / back); }
static float beam_loss(float off, float gain, float back) {
    if (back <= 0) return 0;
    float width = MIN(68.0f, sqrtf(28000 / powf(10, (gain + 2.15f) / 10)));
    float k = 12 * (1 / (width * width) - 1 / (78.0f * 78.0f));
    return back * beam_part(k, fabsf(off), back) / beam_part(k, 180, back);
}

typedef enum { DIPOLE, BEAM, VERTICAL, SKYLOOP, LOOP, MAGNETIC, KINDS } Kind;
static const char *const KIND[KINDS] = {"dipole", "beam", "vertical", "skyloop", "loop", "magnetic"};
typedef struct {
    Kind kind;
    float height, gain, back, loss; /* m above the ground; dB over a dipole; front to back; what a magnetic loop turns into heat */
    Ground ground;
} Model;

/* The gains for the whole MHz from ``first`` to ``last``. */
static void antenna(Antenna *to, const Model *m, float off, int first, int last) {
    float lost = 0;
    /* VOACAP type 22 stands on the ground, a quarter wave on every frequency, and has the losses in the ground in it. */
    const float x = 0.25f;
    if (m->kind == VERTICAL) lost = (((6416.702573f * x - 6091.33295f) * x + 2179.890548f) * x - 364.8173803f) * x + 25.64620146f;
    if (m->kind == MAGNETIC) lost = m->loss;
    *to = (Antenna){.low = 2, .high = 30};
    for (int i = 1; i <= 30; i++) to->loss[i] = -lost;
    for (int mhz = MAX(first, 2); mhz <= MIN(last, 30); mhz++) {
        /* A standing full-wave loop (delta, quad) is a dipole at its average height with 1 dB more. */
        Dipole d = dipole(mhz, -0.5f, m->height, m->ground, m->kind == BEAM ? m->gain : m->kind == LOOP ? 1 : 0);
        float less = m->kind == BEAM ? beam_loss(off, m->gain, m->back) : 0;
        float turn = 2 * x * 6.283185f, h = 6.283f * x, ra = 0, power = 0, hm = 6.2832f * m->height * mhz / 299.7925f;
        float reta = off * 0.017453293f, sb = sinf(reta), cb = cosf(reta);
        if (m->kind == VERTICAL) {
            float ci4, si4, ci2, si2;
            cisi(2 * turn, &ci4, &si4);
            cisi(turn, &ci2, &si2);
            ra = 30 * (-0.5f * cosf(turn) * (0.577215f + logf(2 * turn) - ci4) + (1 + cosf(turn)) * (0.577215f + logf(turn) - ci2) + sinf(turn) * (0.5f * si4 - si2));
        }
        /* Close to the ground a small loop needs more power for the same current: over a perfect ground the total must stay what goes in. */
        for (int i = 0; i < 40; i++) {
            float q = (i + 0.5f) / 40, c = cosf(hm * q);
            power += 1.5f * (1 + q * q) * c * c / 40;
        }
        for (int el = 0; el <= 90; el++) {
            float delta = el * 0.01745329f, *gain = &to->gain[el + 1][mhz];
            switch (m->kind) {
            case BEAM:
                *gain = MAX(dipole_gain(&d, off, delta) - less * (1 - overhead(delta)), (float)LOWEST);
                break;
            case SKYLOOP: { /* lying: dipoles in every direction together */
                float sum = 0;
                for (int way = 0; way < 90; way += 15) sum += powf(10, dipole_gain(&d, way + 7.5f, delta) / 10);
                *gain = MAX(decibel(sum / 6), (float)LOWEST);
                break;
            }
            case VERTICAL:
            case MAGNETIC: {
                if (delta <= 0) {
                    *gain = LOWEST;
                    break;
                }
                Bounce o = bounce(m->ground, delta, mhz);
                float q = o.sin;
                if (m->kind == MAGNETIC) { /* both ways in the plane of the loop, and at high angles all round */
                    float phase = 2 * hm * q;
                    *gain = MAX(decibel(1.5f / power * (cb * cb * vertically(o, phase) + sb * sb * q * q * turned(o, phase))) - lost, (float)LOWEST);
                    break;
                }
                float top = cosf(h * q) - cosf(h);
                if (top == 0) top = 0.00000001f;
                float bprim = atanf((sinf(h * q) - q * sinf(h)) / top);
                float field = (cosf(h * q) - cosf(h)) / (o.cos * cosf(bprim));
                *gain = decibel(30 * field * field * vertically(o, 2 * bprim) / ra) - lost; /* VOACAP lets this one go below its floor */
                break;
            }
            default:
                *gain = dipole_gain(&d, off, delta);
            }
        }
    }
}

/* ------------------------------------------------------------------------ the map */

typedef struct {
    int step, part, parts, month;
    double lat, lon, mhz, snr, hour, ssn, power, noise, toward;
    bool far;
    Model model;
} Question;

static double wrap(double degrees) {
    degrees = fmod(degrees, 360);
    return degrees < 0 ? degrees + 360 : degrees;
}

/* The direction to leave in, the short way. */
static double bearing(double lat, double lon, double toLat, double toLon) {
    const double R = 3.14159265358979323846 / 180;
    double d = (toLon - lon) * R, a = lat * R, c = toLat * R;
    return wrap(atan2(sin(d) * cos(c), cos(a) * sin(c) - sin(a) * cos(c) * cos(d)) / R);
}

/* How far a bearing is from where the antenna radiates to, in whole degrees. */
static int off_front(const Question *q, double way) {
    if (q->model.kind == VERTICAL || q->model.kind == SKYLOOP) return 0;
    double off = wrap(way - q->toward);
    if (off > 180) off = 360 - off;
    if (q->model.kind != BEAM && off > 90) off = 180 - off; /* as strong to the other side */
    return (int)rint(off);
}

/* The powers, the noise and what else belongs to the whole map. */
static void apply(const Question *q, const Antenna *there) {
    start();
    psc[4] = 0; /* no sporadic E */
    noise = (int)q->noise;
    amind = 3;
    amin = amind * d2r;
    rsn = (float)q->snr;
    lufp = 90;
    npsl = q->far;
    pwrdba = 30 + 10 * log10f((float)((q->power > 1e-6 ? q->power : 1e-6) / 1000));
    rxAntenna = there;
    memset(frel, 0, sizeof frel);
    frel[1] = (float)q->mhz;
}

/* The chance to be heard at one place, 0 to 1. ``way``: the tables of the antenna, made when they are first asked for. */
static float chance(const Question *q, Antenna *way[181], double lat, double lon) {
    double to = bearing(q->lat, q->lon, lat, lon);
    int off = off_front(q, q->far ? to + 180 : to), mhz = (int)q->mhz;
    if (!way[off]) {
        if (!(way[off] = malloc(sizeof(Antenna)))) exit(1);
        antenna(way[off], &q->model, off, mhz, mhz + 1);
    }
    txAntenna = way[off];
    circuit(q->lat, q->lon, lat, lon);
    predict((float)q->hour, false);
    float r = reliab[1];
    return isfinite(r) ? MIN(MAX(r, 0.0f), 1.0f) : 0;
}

static int map(const Question *q) {
    static Antenna there;
    static Antenna *way[181];
    unsigned char record[1 + 360];
    int rows = 180 / q->step, cols = 360 / q->step;
    /* What the other station has is not known: a dipole at 10 m that radiates this way. */
    antenna(&there, &(Model){DIPOLE, 10, 0, 0, 0, {13, 0.005f}}, 0, (int)q->mhz, (int)q->mhz + 1);
    apply(q, &there);
    for (int row = q->part; row <= rows; row += q->parts) {
        record[0] = row;
        for (int col = 0; col < cols; col++) /* a pole is one place */
            record[1 + col] = col && row % rows == 0 ? record[1] : (unsigned char)(chance(q, way, row * q->step - 90, col * q->step - 180) * 255 + 0.5f);
        if (fwrite(record, 1, 1 + cols, stdout) != (size_t)(1 + cols) || fflush(stdout)) return 1; /* nobody listens any more */
    }
    return 0;
}

/* ------------------------------------------------------------------------ the program */

static const Month *months(const char *name) {
    static Month all[12];
    _Static_assert(sizeof all == 556608, "the coefficients");
    FILE *f = fopen(name, "rb");
    bool whole = f && fread(all, sizeof all, 1, f) == 1 && fgetc(f) == EOF;
    if (f) fclose(f);
    return whole ? all : NULL;
}

static bool value(Question *q, const char *name, const char *text) {
    if (!strcmp(name, "antenna")) {
        for (int i = 0; i < KINDS; i++)
            if (!strcmp(text, KIND[i])) {
                q->model.kind = i;
                return true;
            }
        return false;
    }
    char *end;
    double v = strtod(text, &end);
    if (end == text || *end || !isfinite(v)) return false;
    struct { const char *name; double low, high; int *whole; double *real; float *single; } known[] = {
        {"step", 2, 30, &q->step, 0, 0}, {"part", 0, 63, &q->part, 0, 0}, {"parts", 1, 64, &q->parts, 0, 0}, {"month", 1, 12, &q->month, 0, 0},
        {"lat", -90, 90, 0, &q->lat, 0}, {"lon", -180, 180, 0, &q->lon, 0}, {"mhz", 2, 30, 0, &q->mhz, 0}, {"snr", -30, 100, 0, &q->snr, 0},
        {"hour", 0, 24, 0, &q->hour, 0}, {"ssn", 0, 300, 0, &q->ssn, 0}, {"power", 0.001, 10000, 0, &q->power, 0}, {"noise", 100, 200, 0, &q->noise, 0},
        {"toward", -360, 360, 0, &q->toward, 0}, {"height", 1, 200, 0, 0, &q->model.height}, {"gain", -10, 30, 0, 0, &q->model.gain},
        {"back", 0, 60, 0, 0, &q->model.back}, {"loss", 0, 40, 0, 0, &q->model.loss}, {"dielectric", 1, 100, 0, 0, &q->model.ground.dielectric},
        {"conductivity", 0.0001, 10, 0, 0, &q->model.ground.conductivity},
    };
    if (!strcmp(name, "long")) {
        q->far = v != 0;
        return v == 0 || v == 1;
    }
    for (size_t i = 0; i < sizeof known / sizeof *known; i++) {
        if (strcmp(name, known[i].name)) continue;
        if (v < known[i].low || v > known[i].high || (known[i].whole && v != rint(v))) return false;
        if (known[i].whole) *known[i].whole = (int)v;
        if (known[i].real) *known[i].real = v;
        if (known[i].single) *known[i].single = (float)v;
        return true;
    }
    return false;
}

#ifndef PISCU_TEST
int main(int argc, char **argv) {
    Question q = {.step = 10, .parts = 1, .month = 1, .mhz = 14.1, .snr = 31, .hour = 12, .ssn = 80, .power = 100, .noise = 145,
                  .model = {DIPOLE, 10, 5, 20, 3, {13, 0.005f}}};
    if (argc < 2) return fputs("usage: piscu-voacap COEFFICIENTS name=value...\n", stderr), 2;
    for (int i = 2; i < argc; i++) {
        char *is = strchr(argv[i], '=');
        if (is) *is = 0;
        if (!is || !value(&q, argv[i], is + 1)) return fprintf(stderr, "wrong: %s\n", argv[i]), 2;
    }
    if (180 % q.step || q.part >= q.parts) return fputs("wrong: step or part\n", stderr), 2;
    if (q.hour == 0) q.hour = 24;
#ifdef __linux__
    /* Only what nobody else wants: the sound, the scope and the decoder go first. */
    setpriority(PRIO_PROCESS, 0, 19);
    sched_setscheduler(0, SCHED_IDLE, &(struct sched_param){0});
#else
    _setmode(1, _O_BINARY);
#endif
    const Month *all = months(argv[1]);
    if (!all) return fprintf(stderr, "no coefficients: %s\n", argv[1]), 1;
    redmap(&all[q.month - 1], q.month, (float)q.ssn);
    return map(&q);
}
#endif
