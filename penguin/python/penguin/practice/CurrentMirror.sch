v {xschem version=3.4.7 file_version=1.2
* SPDX-License-Identifier: GPL-3.0-or-later
}
G {}
K {}
V {}
S {}
E {}
N 0 0 60 0 {lab=REF}
N -40 -90 -40 -30 {lab=REF}
N -40 -60 30 -60 {lab=REF}
N 30 -60 30 0 {lab=REF}
N 100 -90 100 -30 {lab=OUT}
N -40 30 -40 80 {lab=GND}
N 100 30 100 80 {lab=GND}
N -40 80 100 80 {lab=GND}
N -40 0 -60 0 {lab=GND}
N -60 0 -60 80 {lab=GND}
N -60 80 -40 80 {lab=GND}
N 100 0 120 0 {lab=GND}
N 120 0 120 80 {lab=GND}
N 100 80 120 80 {lab=GND}
N 30 80 30 100 {lab=GND}
C {MN.sym} 0 0 0 1 {name=M1 model=NMOS w=6.8u l=1u nf=2 m=1 spiceprefix=X}
C {MN.sym} 60 0 0 0 {name=M2 model=NMOS w=6.8u l=1u nf=2 m=1 spiceprefix=X}
C {devices/iopin.sym} -40 -90 3 0 {name=p1 lab=REF}
C {devices/iopin.sym} 100 -90 3 0 {name=p2 lab=OUT}
C {devices/iopin.sym} 30 100 1 0 {name=p3 lab=GND}
