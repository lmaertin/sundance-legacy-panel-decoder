# sundance_panel – sigrok decoder

Reverse engineered. Tested with sigrok-cli 0.7.2 against all recordings and live; not yet tested in PulseView.

Without installing: `SIGROKDECODE_DIR=<repo>/decoder sigrok-cli ...` (the recording .zip files can be passed directly with `-i`).

To install: copy the `sundance_panel/` folder to
`~/.local/share/libsigrokdecode/decoders/` and restart PulseView/sigrok-cli.

Channels (example wiring): CLK=D7, STB=D6, DATA=D5, KEYS=D4.
Sample rate at least 8 MHz (the decoder warns below that).

    sigrok-cli -i recording.sr -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key

Live (example fx2lafw):

    sigrok-cli -d fx2lafw --config samplerate=8m --continuous \
      -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key

Options: `show` = text_change (default) | any_change | every_frame,
`rotation` = auto | normal | rotated, `bits` = yes | no.

Annotations: key, text, bytes, state, bit, warn. Stacking: OUTPUT_PYTHON
emits ['frame', {keys, bytes, text, inverted, rotated}] per frame.

Known: 7-segment digits in bytes 6..9 (byte 9 leftmost, active low, bit 7 = dp),
frames alternately inverted, invert key = digit order reversed and glyphs
rotated by 180°, clock mode shown as `HH:MM`. Key positions and the learned
symbol bits are in `docs/protocol.md`; the decoder reports key positions only.
