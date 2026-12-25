"""DFU flasher for keyboards with NI's bootloader; mirrors NI KKMUpdater 3.17.0 (standard DFU 1.1)."""
import sys, time, struct, argparse
import usb.core, usb.util, usb.backend.libusb1 as L

BE = L.get_backend(find_library=lambda x: '/opt/homebrew/lib/libusb-1.0.dylib')
VID = 0x17cc
DFU_DETACH, DFU_DNLOAD, DFU_GETSTATUS, DFU_CLRSTATUS, DFU_GETSTATE, DFU_ABORT = 0, 1, 3, 4, 5, 6
STATES = {0: 'appIDLE', 1: 'appDETACH', 2: 'dfuIDLE', 3: 'dfuDNLOAD-SYNC', 4: 'dfuDNBUSY', 5: 'dfuDNLOAD-IDLE',
          6: 'dfuMANIFEST-SYNC', 7: 'dfuMANIFEST', 8: 'dfuMANIFEST-WAIT-RESET', 9: 'dfuUPLOAD-IDLE', 10: 'dfuERROR'}


def find():
    return list(usb.core.find(find_all=True, idVendor=VID, backend=BE))


def dfu_info(d):
    raw = bytes(d.ctrl_transfer(0x80, 6, 0x0200, 0, 1024))
    i, cur, info = 0, None, None
    while i + 1 < len(raw):
        l, t = raw[i], raw[i + 1]
        if l < 2 or i + l > len(raw) or (t == 4 and l < 9):
            raise SystemExit('Malformed USB descriptor')
        if t == 4:
            cur = raw[i + 2:i + 8]  # ifnum, alt, neps, class, subclass, proto
        if t == 0x21 and l >= 7 and cur is not None and cur[3] == 0xfe and cur[4] == 1:
            info = dict(iface=cur[0], proto=cur[5], attrs=raw[i + 2],
                        timeout=raw[i + 3] | raw[i + 4] << 8, xfer=raw[i + 5] | raw[i + 6] << 8)
        i += l
    return info


def status(d, iface):
    s = bytes(d.ctrl_transfer(0xA1, DFU_GETSTATUS, 0, iface, 6, timeout=5000))
    if len(s) != 6:
        raise SystemExit('Incomplete DFU status')
    return s[0], s[1] | s[2] << 8 | s[3] << 16, s[4]


def flash_type(d):
    return bytes(d.ctrl_transfer(0xC0, 0xB3, 0, 1, 4, timeout=1000))


def describe(d):
    info = dfu_info(d)
    print(f'  {d.idVendor:04x}:{d.idProduct:04x} bcdDevice={d.bcdDevice:#06x} dfu={info}')
    return info


def cmd_enter(a):
    devs = find()
    if len(devs) != 1 or devs[0].idProduct not in (0x1860, 0x1862):
        raise SystemExit('Connect exactly one M32')
    d = devs[0]
    info = describe(d)
    if not info or info['proto'] not in (1, 2):
        raise SystemExit('Missing M32 DFU interface')
    if info['proto'] == 2:
        print('already in DFU mode'); return
    print('flash type:', flash_type(d))
    print('sending DFU_DETACH wValue=%d wIndex=%d' % (info['timeout'], info['iface']))
    try:
        d.ctrl_transfer(0x21, DFU_DETACH, info['timeout'], info['iface'], None, timeout=5000)
    except usb.core.USBError as e:
        print('  detach returned', e, '(device may have dropped off the bus, expected)')
    usb.util.dispose_resources(d)
    for _ in range(20):
        time.sleep(0.5)
        devs = find()
        if len(devs) == 1 and devs[0].idProduct == 0x1862:
            dd = devs[0]
            try:
                inf = dfu_info(dd)
            except usb.core.USBError:
                continue
            if inf and inf['proto'] == 2:
                print('DFU mode device:'); describe(dd)
                try:
                    print('  state:', STATES.get(status(dd, inf['iface'])[2]))
                except usb.core.USBError as e:
                    print('  getstatus error', e)
                try:
                    print('  flash type (DFU mode):', flash_type(dd))
                except usb.core.USBError as e:
                    print('  flash type error', e)
                return
    raise SystemExit('M32 update mode not confirmed')


def validate_image(img):
    if not 66 <= len(img) <= 0x18800:
        raise SystemExit('Invalid M32 image size')
    sp, reset = struct.unpack_from('<II', img)
    if not 0x20000000 < sp <= 0x20005000 or sp % 8:
        raise SystemExit('Invalid M32 stack pointer')
    entry = (reset & ~1) - 0x08003000
    if not reset & 1 or entry < 64 or entry + 2 > len(img):
        raise SystemExit('Reset handler must be Thumb code inside this M32 image')
    if img[entry:entry+2] in (bytes(2), bytes([255, 255])):
        raise SystemExit('Reset handler starts with blank data')


def confirm_restart():
    for _ in range(20):
        time.sleep(0.5)
        devs = find()
        if len(devs) == 1 and devs[0].idProduct == 0x1860:
            try:
                info = dfu_info(devs[0])
            except usb.core.USBError:
                continue
            if info and info['proto'] == 1:
                print('M32 reconnected in application mode')
                return
    if len(devs) == 1 and devs[0].idProduct == 0x1862:
        raise SystemExit('M32 still in DFU mode. Retry with a verified image.')
    raise SystemExit('M32 restart not confirmed. Check the device before retrying.')


def cmd_flash(a):
    with open(a.image, 'rb') as source:
        img = source.read()
    validate_image(img)
    for _ in range(50):                    # the bootloader may still be enumerating
        devs = find()
        if len(devs) == 1:
            break
        time.sleep(0.1)
    if len(devs) != 1 or devs[0].idProduct != 0x1862:
        raise SystemExit('Connect exactly one M32 in DFU mode')
    d = devs[0]; info = describe(d)
    if not info or info['proto'] != 2 or not info['xfer']:
        raise SystemExit('Invalid M32 DFU interface')
    # the bootloader stalls the 0xB3 flash-type request; it is checked in app mode by `enter`
    st, _, state = status(d, info['iface'])
    if state == 10:
        d.ctrl_transfer(0x21, DFU_CLRSTATUS, 0, info['iface'], None)
        st, _, state = status(d, info['iface'])
    if st or state != 2:
        raise SystemExit('M32 DFU is not idle. Reconnect before retrying.')
    xfer = info['xfer']
    blocks = [img[i:i + xfer] for i in range(0, len(img), xfer)]
    print(f'writing {len(img)} bytes in {len(blocks)} blocks of {xfer}')
    t0 = time.time()
    for n, blk in enumerate(blocks + [b'']):
        sent = d.ctrl_transfer(0x21, DFU_DNLOAD, n, info['iface'], blk if blk else None, timeout=5000)
        if sent != len(blk):
            raise SystemExit(f'block {n}: incomplete USB write')
        for _ in range(1000):
            st, poll, state = status(d, info['iface'])
            if st != 0 or state == 10:
                raise SystemExit(f'block {n}: status {st} state {STATES.get(state)}')
            if state in (5, 2) or (not blk and state in (0, 6, 7, 8)):
                break
            if poll > 10000:
                raise SystemExit('Excessive DFU poll interval')
            time.sleep(max(poll, 1) / 1000)
        else:
            raise SystemExit(f'block {n}: timed out')
        if n % 100 == 0 or not blk:
            print(f'  block {n}/{len(blocks)} state={STATES.get(state)} {time.time() - t0:.1f}s', flush=True)
    print('manifest phase; state', STATES.get(state))
    for _ in range(20):
        if state in (2, 8, 0):
            break
        try:
            st, poll, state = status(d, info['iface'])
        except usb.core.USBError as e:
            if getattr(e, 'errno', None) != 19 and 'no such device' not in str(e).lower():
                raise SystemExit(f'Finalization transfer failed: {e}')
            print('Device disconnected during finalization. Checking for restart.')
            break
        if st or state == 10:
            raise SystemExit(f'Finalization failed: status {st}, state {state}')
        if state in (2, 8, 0):
            break
        if state not in (6, 7) or poll > 10000:
            raise SystemExit('Invalid DFU finalization response')
        time.sleep(max(poll, 50) / 1000)
    else:
        raise SystemExit('Firmware finalization timed out')
    if state == 2:
        print('sending DFU_DETACH to return to app')
        try:
            d.ctrl_transfer(0x21, DFU_DETACH, info['timeout'], info['iface'], None, timeout=5000)
        except usb.core.USBError as e:
            print('  ', e)
    usb.util.dispose_resources(d)
    confirm_restart()


p = argparse.ArgumentParser()
sp = p.add_subparsers(dest='cmd', required=True)
sp.add_parser('info').set_defaults(f=lambda a: [describe(x) for x in find()])
sp.add_parser('enter').set_defaults(f=cmd_enter)
f = sp.add_parser('flash'); f.add_argument('image'); f.add_argument('--expect-type', default='none'); f.set_defaults(f=cmd_flash)
a = p.parse_args(); a.f(a)
