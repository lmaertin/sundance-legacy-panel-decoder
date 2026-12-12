# sundance_panel – sigrok protocol decoder

Decodes the 96-bit bus between a pre-2016 Sundance 880 spa controller and its control panel (reverse engineered; tested with sigrok-cli 0.7.2, PulseView untested). Protocol: [../../docs/protocol.md](../../docs/protocol.md).

Without installation:

    SIGROKDECODE_DIR=<repo>/decoder sigrok-cli -i capture.sr \
      -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key

Capture `.zip` files from `recordings/` can be used directly with `-i`.

Installation: copy the folder `sundance_panel/` to `~/.local/share/libsigrokdecode/decoders/` and restart PulseView/sigrok-cli.

Channels: CLK, STB, DATA, KEYS (default wiring D7, D6, D5, D4). Sample at 8 MHz or more (the decoder warns below that).

Live (fx2lafw):

    sigrok-cli -d fx2lafw --config samplerate=8m --continuous \
      -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key

Options: `show` = text_change (default) | any_change | every_frame; `rotation` = auto | normal | rotated; `bits` = yes | no.

Annotations: key, text, bytes, state, bit, warn. Stacking: OUTPUT_PYTHON delivers per frame `['frame', {keys, bytes, text, inverted, rotated}]`.

Known limitation: the decimal point is missing in about 20 % of frames on the bus; the decoder prints the text of each frame as is, so with `show=text_change` a temperature may briefly appear without its dot (e.g. `315C`). Symbol bits (bytes 0–5) are not named by the decoder; use `tools/sundance_client.py` with the profile for that.
