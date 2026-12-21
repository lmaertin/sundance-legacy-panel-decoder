# Connecting to the spa controller cable (J7)

Reference: discussion in [ccutrer/balboa_worldwide_app#97 "Support for Sundance 880 2012"](https://github.com/ccutrer/balboa_worldwide_app/issues/97). The statements below are taken from that issue (contributors suaveolent, pete-jorgensen, lmaertin) unless marked otherwise. Level: **third-party source / single measurements**, not re-measured for this document.

## Hardware

- Panel: Sundance Spas control panel LCD, P/N **6600-882** (880 series, 2 pumps, 2012 model).
- The panel plugs into connector **J7** on the spa controller board with a **2×5 (10-pin) ribbon cable**. This is the 96-bit bus described in [protocol.md](protocol.md).
- The second cable from the panel, a **mini-DIN**, goes to the LED controller (DCU, Rosstech DCU706B). It carries only the light commands. The [SunSmart installation guide (6530-516 Rev A)](third_party/sundance_sunsmart_installation_guide_6530-516_RevA.pdf) also shows J7 as the connection to the spa controller and the mini-DIN as the LED link.
- This is **not** RS-485: there is no `7E … 7E` UART framing, but a clocked, latch-delimited shift-register bus. An RS-485/RS-422 adapter only shows noise; a logic analyzer is needed (see the comparison with the Sundance 780 in [balboa_worldwide_app#97](https://github.com/ccutrer/balboa_worldwide_app/issues/97)).

## Tapping the cable

Setup used for the recordings in this repository (lmaertin, in [balboa_worldwide_app#97](https://github.com/ccutrer/balboa_worldwide_app/issues/97)):

- A **2×5 ribbon extension cable with a third connector** crimped onto it: controller J7 ↔ panel stays connected, and the third connector goes to the logic analyzer.
- The logic analyzer has the same 2×5 connector, so the analyzer channel numbers D0–D7 follow the J7 pin order. **Do not plug it in 1:1, though:** J7 pins 2 and 4 carry 12 V (measured later), which would reach analyzer inputs rated for about 5 V. Connect only pins 5–8 and 10 with single wires (see the table in the [README](../README.md#first-steps-with-a-logic-analyzer)).
- Orientation: the side of the socket with the **gap** is on the same side as the **nose** (key) of the original display connector.
- The cable is made by hand from two 2×5 IDC plugs, one 2×5 IDC socket and 10-wire ribbon cable. The key (nose) of the standard 2×5 IDC connector that goes into the spa controller must be **cut off**, otherwise it does not fit into the controller's socket; the notch still lines up.

With this cable, the signals in this repository appear on CLK = D7, STB = D6, DATA = D5, KEYS = D4 (measured, see [protocol.md](protocol.md)). D0–D3 are not used by the decoder.

## Measured pinout (this repository, 2026-12-12)

Measured on our 2014 spa with Dupont wires on the tap and a multimeter against pin 10; details and method in [reproducing_measurements.md](reproducing_measurements.md).

The 2×5 connector has the odd pins in one row and the even pins in the other; pin 1 is marked with a triangle. Seen with pin 1 at the top left:

| | | | | | |
|---|---|---|---|---|---|
| **odd row** | **1**: 5 V (4.95 V) | **3**: 5 V (4.94 V) | **5**: KEYS (2.6–2.7 V) | **7**: STB (≈0 V) | **9**: GND |
| **even row** | **2**: **12 V** (12.19 V) | **4**: **12 V** (12.20 V) | **6**: DATA (4.52 V) | **8**: CLK (4.89 V) | **10**: GND |

Signal voltages are averages (multimeter). The 12 V pins 2 and 4 sit in the even row next to pin 1 and 3. With a 1:1 cable they land on analyzer inputs CH2/CH4 (D1/D3) – **do not plug the analyzer 1:1**; use single wires on pins 5–8 and 10.

The third-party table below shows the same layout turned by 180° (GND on the left): its GND column is pins 9/10, its upper row is our even row read from pin 8 to pin 2 (≈4.9, ≈4.9, 12, 12 V), its lower row our odd row from pin 7 to pin 1 (≈0, ≈2.7, ≈5, ≈5 V).

## Voltages on J7 (third-party measurement)

Measured by suaveolent on a 2012 Sundance 880 (multimeter, DC, pin labels as in [balboa_worldwide_app#97](https://github.com/ccutrer/balboa_worldwide_app/issues/97)):

| | | | | |
|---|---|---|---|---|
| **label** | D6 | D4 | D2 | D0 |
| GND | 4.95 V | 4.95 V | **12.23 V** | **12.23 V** |
| GND | 0.05 V | 2.74 V | 4.97 V | 4.98 V |
| **label** | D7 | D5 | D3 | D1 |

> [!WARNING]
> Two J7 pins carry **about 12 V**. Most cheap logic analyzers (e.g. Saleae Logic clones) tolerate only about 5 V on their inputs. suaveolent explicitly warns against connecting the analyzer directly to these pins.
>
> It is not confirmed that the pin labels in this table match the channel numbers of the 1:1 analyzer cable described above. Static voltages measured with a multimeter (e.g. 0.05 V on the pin labeled D7) also do not fit a clock that idles high on D7 directly. So measure J7 yourself, identify the 12 V pins and leave them out of your adapter (cut those wires on the analyzer side or use individual probe wires), or put a level shifter or voltage divider in between. Connect analyzer GND to a GND pin of J7.

## Sample rate

At 1 MHz the captures are undersampled (fragmented frames). Use at least **8 MHz**; 24 MHz is even more stable.

## Related

- Sundance 780 / 680 boards use a real RS-485 bus (115200 8N1, `7E` framing): [HyperActiveJ/sundance780-jacuzzi-balboa-rs485-tcp](https://github.com/HyperActiveJ/sundance780-jacuzzi-balboa-rs485-tcp), [pete-jorgensen/SundanceHotTub2MQTT](https://github.com/pete-jorgensen/SundanceHotTub2MQTT). Not applicable to the 880 J7 bus.
- The DCU706B also sends the water temperature on 433 MHz; a decoder exists in rtl_433 ([merbanan/rtl_433#2612](https://github.com/merbanan/rtl_433/issues/2612)).
- For a permanent installation see the bridge in this repository ([hardware.md](hardware.md), [../firmware/README.md](../firmware/README.md)). An earlier capture setup with a Raspberry Pi Zero W and the logic analyzer: [lmaertin/sundance-capture-cockpit](https://github.com/lmaertin/sundance-capture-cockpit).
