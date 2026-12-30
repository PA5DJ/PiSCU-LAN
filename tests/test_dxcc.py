import pytest
from piscu_lan.web import dxcc

CTY = """\
Fed. Rep. of Germany:     14:  28:  EU:   51.00:   -10.00:    -1.0:  DL:
    DA,DB,DK,DL,=DL0XYZ/P;
Italy:                    15:  28:  EU:   42.82:   -12.58:    -1.0:  I:
    I;
Sicily:                   15:  28:  EU:   37.50:   -14.00:    -1.0:  *IT9:
    IT9,=IQ1XX/9;
Liechtenstein:            14:  28:  EU:   47.13:    -9.57:    -1.0:  HB0:
    HB0;
Switzerland:              14:  28:  EU:   46.87:    -8.12:    -1.0:  HB:
    HB;
Netherlands:              14:  27:  EU:   52.28:    -5.47:    -1.0:  PA:
    PA,PD,PI;
United States:            05:  08:  NA:   37.53:    91.67:     5.0:  K:
    AA,K,N,W,
    =KL7ABC(5)[8]<30.00/80.00>{NA}~6.0~;
Guantanamo Bay:           08:  11:  NA:   20.00:    75.00:     5.0:  KG4:
    KG4;
Alaska:                   01:  01:  NA:   61.40:   148.87:     8.0:  KL:
    KL,NL(1)[2];
Asiatic Russia:           17:  30:  AS:   55.88:   -84.08:    -7.0:  UA9:
    R8,R9(17),UA9;
Canary Islands:           33:  36:  AF:   28.32:    15.85:     0.0:  EA8:
    EA8;
"""


@pytest.mark.parametrize("call, name", [
    ("DL1ABC", "Germany"), ("dl1abc/p", "Germany"), ("DL0XYZ/P", "Germany"), ("HB9ABC", "Switzerland"), ("HB0/DL1ABC", "Liechtenstein"),
    ("DL1ABC/HB0", "Liechtenstein"), ("DL1ABC/MM", ""), ("DL1ABC/QRP", "Germany"), ("K1ABC", "U.S.A."), ("W1AW/4", "U.S.A."), ("KL7XYZ", "Alaska"),
    ("KL7ABC", "U.S.A."), ("NL7X", "Alaska"), ("KG4AB", "Guantanamo Bay"), ("KG4ABC", "U.S.A."), ("KG4A", "U.S.A."), ("IT9ABC", "Italy"),
    ("IQ1XX/9", "Italy"), ("R9ABC", "AS Russia"), ("<PA5DJ>", "Netherlands"), ("EA8ABC", "Canary Is."), ("ZZ1ABC", ""), ("", ""), ("/", ""),
])  # fmt: skip
def test_the_entity_of_a_callsign(call, name):
    assert dxcc.Countries(CTY).of(call) == name


def test_what_a_logbook_wants_to_have():
    csv = "DL,Fed. Rep. of Germany,230,EU,14,28,51.00,-10.00,-1.0,DA DB;\nKL,Alaska,6,NA,1,1,61.40,148.87,8.0,KL;\n*IT9,Sicily,248,EU,15,28,37.50,-14.00,-1.0,IT9;\n"
    known = dxcc.Countries(CTY, csv)
    assert known.about("DL1ABC/P") == {"country": "Fed. Rep. of Germany", "dxcc": "230", "cqz": "14", "ituz": "28"}
    assert known.about("NL7X") == {"country": "Alaska", "dxcc": "6", "cqz": "1", "ituz": "2"}
    assert known.about("IT9ABC")["country"] == "Sicily" and known.about("IT9ABC")["dxcc"] == "248"
    assert known.about("R9ABC") == {"country": "Asiatic Russia", "cqz": "17", "ituz": "30"}  # no number known
    assert known.about("DL1ABC/MM") == {}


def test_without_the_list(tmp_path):
    assert dxcc.load(tmp_path / "cty.dat") is None
    (tmp_path / "cty.dat").write_text("not a list")
    assert dxcc.load(tmp_path / "cty.dat").of("DL1ABC") == ""
