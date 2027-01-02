/* The engine of native/piscu-voacap.c with its insides in view, for test_voacap.py: a question on each line of the input, its numbers on one of the output. */
#define PISCU_TEST
#include "../native/piscu-voacap.c"

static Antenna table(FILE *in) {
    Antenna a = {.low = 2, .high = 30};
    float loss;
    if (fscanf(in, "%f", &loss) != 1) exit(3);
    for (int mhz = 1; mhz <= 30; mhz++) a.loss[mhz] = loss;
    for (int mhz = 1; mhz <= 30; mhz++)
        for (int el = 1; el <= 91; el++)
            if (mhz == 1 ? fscanf(in, "%f", &a.gain[el][1]) != 1 : (a.gain[el][mhz] = a.gain[el][1], 0)) exit(3);
    return a;
}

static void row(const float *of) {
    for (int i = 1; i <= 12; i++) printf(" %.7g", of[i]);
}

int main(int argc, char **argv) {
    const Month *all = argc == 2 ? months(argv[1]) : NULL;
    char what[16], name[16];
    static Antenna tx, rx;
    if (!all) return 2;
    while (scanf("%15s", what) == 1) {
        if (!strcmp(what, "gain")) { /* kind, height, gain, back, loss, ground, off, MHz, elevation */
            Model m = {0};
            Question q = {0};
            float off;
            int mhz, el;
            if (scanf("%15s %f %f %f %f %f %f %f %d %d", name, &m.height, &m.gain, &m.back, &m.loss, &m.ground.dielectric, &m.ground.conductivity, &off, &mhz, &el) != 10) return 3;
            if (!value(&q, "antenna", name)) return 3;
            m.kind = q.model.kind;
            antenna(&tx, &m, off, mhz, mhz);
            printf("%.7g\n", tx.gain[el + 1][mhz]);
        } else if (!strcmp(what, "dipole")) { /* VOACAP's own type 23: height, length, ground, off, MHz, elevation */
            float height, length, off;
            int mhz, el;
            Ground g;
            if (scanf("%f %f %f %f %f %d %d", &height, &length, &g.dielectric, &g.conductivity, &off, &mhz, &el) != 7) return 3;
            Dipole d = dipole(mhz, length, height, g, 0);
            printf("%.7g\n", dipole_gain(&d, off, el * 0.01745329f));
        } else { /* a path */
            double kw, lat, lon, toLat, toLon, hour, pole, spots;
            int month_, far;
            Question q = {0};
            if (scanf("%lf %lf %f %lf %d %d %lf %f %f %f %f %lf %lf %lf %lf %d %lf %lf", &kw, &q.noise, &amind, &q.snr, &lufp, &far, &pole, &psc[1], &psc[2], &psc[3], &psc[4], &lat, &lon,
                      &toLat, &toLon, &month_, &spots, &hour) != 18) return 3;
            float angle_ = amind, es = psc[4];
            int reliability = lufp;
            tx = table(stdin);
            rx = table(stdin);
            q.power = kw * 1000;
            q.far = far;
            q.mhz = 1;
            apply(&q, &rx);
            for (int i = 1; i <= 11; i++)
                if (scanf("%f", &frel[i]) != 1) return 3;
            amind = angle_ > 0 ? angle_ : 3;
            amin = amind * d2r;
            psc[4] = es;
            lufp = reliability;
            gMagneticLat = (float)pole;
            txAntenna = &tx;
            redmap(&all[month_ - 1], month_, (float)spots);
            circuit(lat, lon, toLat, toLon);
            predict((float)hour, true);
            for (int i = 1; i <= 12; i++) xnynois[i] += rneff[i];
            const float *rows[] = {frel, angle, delay, vhigh, cprob, dblos, dbu, dbw, xnynois, sndb, snpr, reliab, dblosl, dblosu, snrlw, snrup};
            for (size_t i = 0; i < sizeof rows / sizeof *rows; i++) row(rows[i]);
            putchar('\n');
        }
    }
    return 0;
}
