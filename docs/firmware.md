# GC553G2 firmware

**Experimental. No physical flash has been verified.** An interrupted or
incompatible write can leave a card unusable. Keep a vendor recovery path
available. Use stable USB power, close capture, audio and lighting software,
and prevent suspend. Back up EDID and record the original settings first.

## Offline plan

```sh
pyavermedia firmware list
pyavermedia firmware fetch GC553G2FwUpdateTool_1.0.10.2.exe
pyavermedia firmware inspect GC553G2FwUpdateTool_1.0.10.2.exe
pyavermedia firmware reflash GC553G2FwUpdateTool_1.0.10.2.exe
```

The package catalog pins SHA-256 hashes of files from
[AVerMedia](https://www.avermedia.com/en/support/download?model_number=GC553G2).
Install 7zip for self-extracting packages. The Linux CLI extracts the image
without running the executable. An extracted
`GC553G2_FW_1.0.10.2_20260601.img` from either vendor package also works.
The dry run verifies the image digest, embedded USB IDs and version, reads
all 25 partitions and constructs the complete packet stream without USB.

## Device operation

```sh
pyavermedia devices
pyavermedia firmware status --port 2-1 --detach
pyavermedia edid backup --port 2-1 --detach > original-edid.json
```

Use the port and serial from discovery. Device writes require both identifiers
and both opt-in flags. This example **writes flash** and reboots the card.

```sh
pyavermedia firmware reflash GC553G2FwUpdateTool_1.0.10.2.exe \
    --port 2-1 --serial "$CARD_SERIAL" --detach --write
```

Only GC553G2 main firmware 1.0.10.0 and 1.0.10.2 with rescue loader
0x07119594 on a USB 3 link are accepted. The target is 1.0.10.2, including
same-version reinstall. The main image includes USB descriptors, EDID and
default settings. This does not update the rescue loader, MCU or lighting
controller. Use AVerMedia's updater for a complete component upgrade.

The Linux transport sends the original image partitions through the RTD2801
loader. It requires device acknowledgements for rescue entry, public-key
identity, each transfer and partition completion. Timeout or rejection stops
the transfer. Do not retry blindly. After requesting reboot the CLI listens
for USB re-enumeration, checks the serial and reads the version. A version
match does not prove byte-for-byte flash contents. If udev events are
unavailable or the device has not returned, check the hardware before proceeding.

```sh
pyavermedia firmware status --expect 1.0.10.2 --port 2-1 --detach
pyavermedia hdmi status --port 2-1 --detach
pyavermedia doctor --port 2-1
pyavermedia record --port 2-1 --seconds 10 qualification.mkv
```

Recheck colour, timing, capture duplication and passthrough behaviour on
the actual rig. No vendor binaries or firmware images are redistributed.

## GC510 microSD updates

Confirm the label **Live Gamer Portable 2 (GC510)**. These files are incompatible
with the Portable 2 Plus. Check the [vendor instructions](https://www.avermedia.com/product-detail/GC510)
for your release. The catalog includes 3.0.0.15 and a beta archive for 3.0.0.16.
The commands below use 3.0.0.15 as an example. Check the installed version
in AVerMedia software first to avoid downgrading.

```sh
pyavermedia firmware status --port 1-1
pyavermedia firmware list
archive=GC510_3.0.0.15_20180518.zip
pyavermedia firmware fetch "$archive"
pyavermedia firmware inspect "$archive"
pyavermedia firmware stage-gc510 "$archive" /media/GC510
pyavermedia firmware verify-gc510 /media/GC510
```

Use a backed-up, supported microSD card (avoid NTFS) in a reader or in
Card-Reader mode. Confirm the mount point. Staging creates a new
`update/LGP2.bin` under the supplied directory and refuses existing update
folders. It checks both ZIP and image digests, then reads back the image.
It does not format, mount, eject or initiate flashing.

Safely eject, disconnect power, insert the card, select PC-Free and reconnect
power. Allow uninterrupted power until the flashing blue light goes out.
Reconnect in PC mode and confirm detection and capture with `doctor`.
Confirm the installed release separately in the vendor utility. The UVC
device revision is not an installed firmware version. Status reports null
and rejects --expect on this model. Verification checks the staged file only.
