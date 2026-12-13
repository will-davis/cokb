pkgname=cokb
pkgver=2.0.0
pkgrel=1
pkgdesc="Pop-up on-screen keyboard for KDE Plasma (Wayland): KWin hotkey, layer-shell overlay, uinput injection"
url="https://github.com/will-davis/cokb"
arch=('any')
# linux-api-headers: injector.py reads key codes from <linux/input-event-codes.h>.
# kwin: the hotkey and pointer position come from a KWin script.
depends=('python' 'python-gobject' 'python-cairo' 'gtk4' 'gtk4-layer-shell' 'linux-api-headers' 'kwin')
install=${pkgname}.install
source=("main.py" "layout.py" "injector.py" "board.py" "config.py"
        "kwin-trigger.js"
        "99-cokb-uinput.rules"
        "uinput-cokb.conf"
        "cokb.desktop"
        "cokb-autostart.desktop")
sha256sums=('SKIP' 'SKIP' 'SKIP' 'SKIP' 'SKIP' 'SKIP' 'SKIP' 'SKIP' 'SKIP' 'SKIP')

package() {
    # Modules live together in /usr/lib/cokb. /usr/bin/cokb is a symlink, and Python resolves
    # symlinks when it sets sys.path[0], so `import layout` etc. find their siblings.
    install -Dm755 "${srcdir}/main.py" "${pkgdir}/usr/lib/${pkgname}/main.py"
    for f in layout.py injector.py board.py config.py; do
        install -Dm644 "${srcdir}/${f}" "${pkgdir}/usr/lib/${pkgname}/${f}"
    done
    install -Dm644 "${srcdir}/kwin-trigger.js" "${pkgdir}/usr/lib/${pkgname}/kwin-trigger.js"
    install -dm755 "${pkgdir}/usr/bin"
    ln -s "/usr/lib/${pkgname}/main.py" "${pkgdir}/usr/bin/${pkgname}"

    # Kernel module load configuration
    install -Dm644 "${srcdir}/uinput-cokb.conf" "${pkgdir}/usr/lib/modules-load.d/${pkgname}.conf"

    # Udev rule for seat-based uaccess
    install -Dm644 "${srcdir}/99-cokb-uinput.rules" "${pkgdir}/usr/lib/udev/rules.d/99-cokb-uinput.rules"

    # Menu entry (toggles), and the daemon's login autostart
    install -Dm644 "${srcdir}/cokb.desktop" "${pkgdir}/usr/share/applications/${pkgname}.desktop"
    install -Dm644 "${srcdir}/cokb-autostart.desktop" "${pkgdir}/etc/xdg/autostart/${pkgname}.desktop"
}
