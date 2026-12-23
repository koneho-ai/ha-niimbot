# NIIMBOT Printer for Home Assistant

Local Bluetooth integration for NIIMBOT label printers (developed for
the **B1 Pro**, 300 dpi; B1/B1 SE/M2-H protocol variants included),
re-implemented in Python following the open-source
[NiimBlue](https://github.com/MultiMote/niimblue)/niimbluelib behaviour.
Black-only printing in v1 — the B1 Pro's red channel is planned next.

Connects on demand through Home Assistant's Bluetooth stack (an ESPHome
Bluetooth proxy works, e.g.
[koneho-ai/esp32-bt-proxy](https://github.com/koneho-ai/esp32-bt-proxy)),
then disconnects so the phone app can use the printer again. Status is
polled every 10 minutes when the printer is advertising.

## Setup

Turn the printer on; Home Assistant should discover it. Otherwise add
the integration manually and pick it from the list or enter its MAC.

Options: default label size (50×30 mm), default density, and optional
online roll-size lookup (below).

## Printing

Service `niimbot.print_image`:

```yaml
action: niimbot.print_image
data:
  image: media-source://media_source/local/label.png  # or URL / local path
  copies: 1
  density: 3
  fit: contain        # contain | cover | stretch
  threshold: 128      # or dither: true
  preview: false      # true renders without printing
```

Every job (preview or print) updates the **Last label** image entity
with the exact 1-bit raster that was/will be printed.

## Entities

Battery, labels remaining/used (from the roll RFID), roll barcode,
detected label size, lid closed, paper inserted, connected, last label
image.

## Roll size detection & privacy

The roll RFID gives a barcode identifying the roll *type* (not the
individual roll) but not its dimensions. Sizes resolve in this order:
service-call override → locally learned cache → optional online lookup
→ configured default.

The online lookup is **off by default**. When enabled, the only thing
sent to NIIMBOT's cloud is the roll barcode — no printer MAC, no roll
uuid/serial, no cookies, no account. Results are cached locally, so
each roll type is looked up at most once. Unavoidable residue: NIIMBOT
sees your IP and which roll type you loaded.

Not affiliated with NIIMBOT.
