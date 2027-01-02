"""What is attached to the Pi, read from the lists Linux already keeps. Nothing is probed, opened or written.

inventory() returns one dictionary for the dashboard: the cameras, USB devices and serial ports, the chips
the kernel has been told about (I2C, SPI, 1-wire, IIO), PWM outputs and the hardware lines of the boot
configuration.

What it cannot see:
  - anything wired to another board. An ESP32 shows up as a USB device and a serial port; the motors and
    sensors on its pins are known only to its firmware.
  - I2C chips that no driver has claimed (a sensor that a script reads directly, say): finding those means
    probing the bus, which this file never does.
  - plain GPIO wiring. A motor driver on bare pins looks like nothing at all.

Only facts that stay the same are listed (no readings), so the result changes only when the hardware does.
"""
from __future__ import annotations

import glob
import os
import re
from typing import Any, Callable, Dict, List

_USB_HINTS = {   # "vendor:product" or "vendor" -> what the device usually is
    "10c4:ea60": "CP210x USB-to-serial chip, as found on ESP32 boards",
    "1a86:7523": "CH340 USB-to-serial chip, as found on ESP32 and Arduino boards",
    "1a86:55d4": "CH9102 USB-to-serial chip, as found on ESP32 boards",
    "1a86:55d3": "CH343 USB-to-serial chip, as found on ESP32 boards",
    "0403": "FTDI USB-to-serial chip",
    "303a": "Espressif board (an ESP32 with built-in USB)",
    "2341": "Arduino board",
    "2a03": "Arduino board",
    "2e8a": "Raspberry Pi Pico or another RP2040 board",
    "16c0": "Teensy or a similar microcontroller board",
    "0483": "STMicroelectronics board",
}
_CAMERAS = {     # sensor chip -> the camera it is sold as
    "imx708": "Raspberry Pi Camera Module 3",
    "imx219": "Raspberry Pi Camera Module 2",
    "ov5647": "Raspberry Pi Camera Module 1",
    "imx477": "Raspberry Pi HQ Camera",
    "imx296": "Raspberry Pi Global Shutter Camera",
    "imx500": "Raspberry Pi AI Camera",
}
_SENSOR = re.compile(r"^(imx|ov|gc|ar|s5k|hm|mira)\d\w*$", re.I)      # camera sensor chips
_ONEWIRE = {"28": "DS18B20 temperature sensor", "10": "DS18S20 temperature sensor",
            "22": "DS1822 temperature sensor", "3b": "MAX31850 thermocouple sensor"}
_BOOT_KEYS = ("dtoverlay=", "dtparam=", "camera_auto_detect=", "enable_uart=", "gpio=")


def _read(path: str, limit: int = 200) -> str:
    try:
        with open(path, "rb") as f:
            return f.read(limit).decode("utf-8", "replace").replace("\x00", " ").strip()
    except OSError:
        return ""


def _driver(device: str) -> str:
    link = device + "/driver"
    return os.path.basename(os.path.realpath(link)) if os.path.exists(link) else ""


def _i2c_chips() -> List[Dict[str, str]]:
    out = []
    for d in sorted(glob.glob("/sys/bus/i2c/devices/*-*")):
        m = re.match(r"(\d+)-([0-9a-f]{4})$", os.path.basename(d))
        if m:
            out.append({"bus": m.group(1), "address": "0x%02x" % int(m.group(2), 16),
                        "name": _read(d + "/name"), "driver": _driver(d)})
    return out


def _model() -> str:
    return _read("/proc/device-tree/model") or _read("/sys/class/dmi/id/product_name")


def _cameras() -> List[str]:
    out = []
    for chip in _i2c_chips():
        if _SENSOR.match(chip["name"]):
            known = _CAMERAS.get(chip["name"].lower())
            out.append("%s%s, on a camera connector (I2C bus %s, address %s)"
                       % (chip["name"], " (%s)" % known if known else "", chip["bus"], chip["address"]))
    seen = set()
    for v in sorted(glob.glob("/sys/class/video4linux/video*")):
        name = _read(v + "/name")
        if _driver(v + "/device") == "uvcvideo" and name and name not in seen:
            seen.add(name)
            out.append("%s, a USB camera" % name)
    return out


def _usb() -> List[str]:
    out = []
    for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
        port = os.path.basename(d)
        if ":" in port or port.startswith("usb"):            # interfaces, and the computer's own root hubs
            continue
        vendor, product = _read(d + "/idVendor"), _read(d + "/idProduct")
        if not vendor or _read(d + "/bDeviceClass") == "09":  # hubs
            continue
        ident = "%s:%s" % (vendor, product)
        name = " ".join(x for x in (_read(d + "/manufacturer"), _read(d + "/product")) if x) or "unnamed device"
        drivers = sorted({_driver(i) for i in glob.glob("%s/%s:*" % (d, port))} - {""})
        hint = _USB_HINTS.get(ident) or _USB_HINTS.get(vendor)
        out.append("%s (%s%s)%s" % (name, ident, ", driver " + ", ".join(drivers) if drivers else "",
                                    ": " + hint if hint else ""))
    return out


def _serial() -> List[str]:
    names = {os.path.realpath(p): os.path.basename(p) for p in glob.glob("/dev/serial/by-id/*")}
    out = []
    for port in sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*")):
        out.append("%s%s" % (port, ": " + names[port] if port in names else ""))
    for port in ("/dev/serial0", "/dev/serial1"):             # the serial pins on the Pi's own header
        if os.path.exists(port):
            out.append("%s: the Pi's own serial pins (%s)" % (port, os.path.basename(os.path.realpath(port))))
    return out


def _i2c() -> List[str]:
    out = ["%s at address %s on bus %s%s" % (c["name"] or "unnamed chip", c["address"], c["bus"],
                                             ", driver " + c["driver"] if c["driver"] else ", no driver")
           for c in _i2c_chips()]
    buses = [os.path.basename(p) for p in sorted(glob.glob("/dev/i2c-*"), key=lambda p: (len(p), p))]
    if buses:
        out.append("buses open to programs: %s" % ", ".join(buses))
    return out


def _spi() -> List[str]:
    out = ["%s (%s)" % (os.path.basename(d), _read(d + "/modalias").replace("spi:", "", 1) or "unknown")
           for d in sorted(glob.glob("/sys/bus/spi/devices/*"))]
    ports = sorted(os.path.basename(p) for p in glob.glob("/dev/spidev*"))
    if ports:
        out.append("ports open to programs: %s" % ", ".join(ports))
    return out


def _onewire() -> List[str]:
    out = []
    for d in sorted(glob.glob("/sys/bus/w1/devices/*")):
        ident = os.path.basename(d)
        if not ident.startswith("w1_bus_master"):
            kind = _ONEWIRE.get(ident.split("-", 1)[0].lower())
            out.append("%s%s" % (ident, ": " + kind if kind else ""))
    return out


def _iio() -> List[str]:
    return [_read(d + "/name") or os.path.basename(d) for d in sorted(glob.glob("/sys/bus/iio/devices/iio:device*"))]


def _pwm() -> List[str]:
    return ["%s with %s output(s)" % (os.path.basename(d), _read(d + "/npwm") or "?")
            for d in sorted(glob.glob("/sys/class/pwm/pwmchip*"))]


def _boot() -> List[str]:
    out: List[str] = []
    for path in ("/boot/firmware/config.txt", "/boot/config.txt"):
        try:
            with open(path, "r", errors="replace") as f:
                lines = f.read(20000).splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.split("#", 1)[0].strip()
            if line.startswith(_BOOT_KEYS) and line not in out:
                out.append(line[:120])
        break
    return out[:40]


# (title, reader, shown even when empty)
_GROUPS = (
    ("Cameras", _cameras, True),
    ("USB devices", _usb, True),
    ("Serial ports", _serial, True),
    ("I2C chips known to the system", _i2c, False),
    ("SPI devices", _spi, False),
    ("1-wire sensors", _onewire, False),
    ("Sensors with a driver (IIO)", _iio, False),
    ("PWM outputs", _pwm, False),
    ("Hardware switched on in the boot configuration", _boot, False),
)


def inventory() -> Dict[str, Any]:
    """Never raises: a list that cannot be read is left out."""
    out: Dict[str, Any] = {"model": "", "groups": []}
    try:
        out["model"] = _model()
    except Exception:
        pass
    for title, reader, always in _GROUPS:
        items: List[str] = []
        try:
            items = _call(reader)
        except Exception:
            pass
        if items or always:
            out["groups"].append({"title": title, "items": items})
    return out


def _call(reader: Callable[[], List[str]]) -> List[str]:
    # no NUL characters: the database refuses them in text, and one odd device name must not lose the list
    return [str(x).replace("\x00", " ")[:300] for x in reader()][:60]


if __name__ == "__main__":
    import json

    print(json.dumps(inventory(), indent=1))
