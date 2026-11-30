// The LunaBSD installer window. The look: printed matter on an instrument
// grid (parchment, ink, one signal red), menus whose choices are swept in
// ink, capitals for short labels only. The answers live here; install.sh
// does the work (installer/luna_installer/app.py starts it).
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

ApplicationWindow {
    id: app
    width: 1180
    height: 760
    minimumWidth: 980
    minimumHeight: 640
    visible: true
    visibility: installer.mode === "kiosk" ? Window.FullScreen : Window.AutomaticVisibility
    title: distroName + " Installer"
    color: cBg
    font.family: fSans
    font.pixelSize: 15

    // ----------------------------------------------------------- design --
    // Text colours meet 4.5:1 on parchment and paper (checked).
    readonly property color cBg: "#D1CDB7"        // parchment
    readonly property color cGrid: "#CAC5AE"      // the grid on it
    readonly property color cPaper: "#DCD8C0"     // raised surfaces; text on ink
    readonly property color cWeak: "#BAB5A1"      // shadows, washes
    readonly property color cDisabled: "#8F8A76"
    readonly property color cSoft: "#58544A"      // secondary text
    readonly property color cInk: "#454138"       // text, bands, rules
    readonly property color cSignal: "#8A3322"    // erasing, errors
    readonly property color cOchre: "#5E4A1C"     // limitations
    readonly property string fSans: "IBM Plex Sans"
    readonly property string fMono: "IBM Plex Mono"
    readonly property string distroName: installer.distro.DISTRO_NAME

    // ---------------------------------------------------------- answers --
    property string language: "en"
    property string layout: "us"
    property bool layoutTouched: false
    property bool zoneTouched: false
    property bool imTouched: false
    property string disk: ""
    property string installMode: ""
    property int sizeGb: 0
    property bool encrypt: false
    property bool diskUsesLoginPassword: true
    property string passphrase: ""
    property bool bootFirst: false
    property string timezone: "UTC"
    property string fullname: ""
    property string username: ""
    property string hostname: installer.distro.DISTRO_ID
    property string password: ""
    property bool sameRootPassword: true
    property string rootPassword: ""
    property string desktop: "kde"
    property bool apps: true
    property bool printing: true
    property bool gaming: false
    property bool dev: false
    property bool firewall: true
    property bool snapshots: true
    property string terminal: "fish"
    property string pkgBranch: "latest"
    property var inputMethods: []
    property bool eraseConfirmed: false
    // the tick under "erase" is for this disk and this way of installing only
    function resetConfirm() { eraseConfirmed = false }
    onDiskChanged: resetConfirm()
    onInstallModeChanged: resetConfirm()

    // ------------------------------------------------------------ pages --
    property int page: 0
    readonly property var steps: ["Welcome", "Language", "Network", "Your computer", "Disk",
                                  "Time zone", "Your account", "Desktop", "Summary", "Install"]
    readonly property int diskPage: 4
    readonly property int summaryPage: 8
    readonly property int installPage: 9
    readonly property int donePage: 10
    // (for the tests: which of the questions are open)
    readonly property bool stopDialogOpen: stopDialog.opened
    readonly property bool leftoverDialogOpen: leftoverDialog.opened
    readonly property bool installOk: installer.installState === "done"
    readonly property Item currentPage: stack.children[stack.currentIndex] || null
    readonly property var probe: installer.probe
    readonly property var hw: probe.hw || ({})
    readonly property var selectedDisk: {
        var ds = probe.disks || []
        for (var i = 0; i < ds.length; i++)
            if (ds[i].name === disk) return ds[i]
        return null
    }
    function stepCode(i) { return "STEP " + (i < 9 ? "0" : "") + (i + 1) + " / 10" }

    // Ask Python a question (installer.evaluate, see luna_installer/app.py):
    // its answer, or null. Pass the inputs as arguments, so that a binding
    // asks again when one of them changes. A slot returning a value would be
    // simpler, but PyQt6 6.11.0 with Qt 6.11.2+ drops every slot result.
    function ask(name) {
        var out = ({})
        installer.evaluate(name, Array.prototype.slice.call(arguments, 1), out)
        return out.json === undefined ? null : JSON.parse(out.json)
    }

    function next() {
        if (installer.installState !== "idle") return
        if (page === summaryPage) beginInstall()
        else if (page < summaryPage) page++
    }
    function back() { if (page > 0 && page <= summaryPage) page-- }

    function setLanguage(code) {
        language = code
        if (!layoutTouched) setLayout(installer.langLayouts[code] || "us", false)
        if (!zoneTouched) timezone = installer.langZones[code] || "UTC"
        if (!imTouched) inputMethods = installer.langIms[code] ? [installer.langIms[code]] : []
    }
    function setLayout(xkb, touched) {
        if (typeof xkb !== "string" || xkb === "") return      // (a table row without a layout)
        layout = xkb
        if (touched) layoutTouched = true
        installer.setKeyboard(xkb)
    }
    function answers() {
        return {
            disk: disk, mode: installMode, size_gb: sizeGb,
            // only checked against (install.sh decides the rest), not written
            free_gb: selectedDisk ? selectedDisk.free_gb : 0, min_gb: probe.min_gb || 30,
            fullname: fullname, username: username, hostname: hostname,
            password: password, root_password: sameRootPassword ? "" : rootPassword,
            encrypt: encrypt, passphrase: diskUsesLoginPassword ? password : passphrase,
            timezone: timezone, boot_first: bootFirst, language: language, layout: layout,
            desktop: desktop, input_methods: inputMethods, terminal: terminal,
            pkg_branch: pkgBranch,
            apps: apps, printing: printing, gaming: gaming, dev: dev,
            firewall: firewall, snapshots: snapshots
        }
    }
    // Python answers by installState (and, when it refuses, a notice): the
    // page follows the state, never a return value.
    function beginInstall() {
        if (installer.installState !== "idle") return
        installer.startInstall(answers())
    }

    // Used by luna-installer --screenshots (demo data only); scenario is
    // LUNA_DEMO (luna_installer/demo.py).
    function gotoPage(i) { page = i }
    function demoFill(scenario) {
        var nonUs = scenario === "nonus-encrypt"
        setLanguage(nonUs ? "de" : "en")
        disk = installer.defaultDiskName
        installMode = "alongside"
        sizeGb = 180
        encrypt = true
        if (nonUs) {
            diskUsesLoginPassword = false
            passphrase = "Correct-Horse-9"
        }
        fullname = "Alex Morgan"
        username = "alex"
        hostname = "alex-thinkpad"
        password = "correct horse battery"
        timezone = "Europe/Berlin"
    }
    function demoInstall() { installer.startInstall(answers()) }

    // ------------------------------------------------- ending the program --
    // While an installation runs, nothing ends the program or the computer
    // (closing the window, Escape, "Try", Restart, Power off): the question
    // "Stop the installation?" opens instead. The installation itself is not
    // part of this window: it goes on if the window is lost.
    function askStop() {
        if (installer.installState === "running") {
            page = installPage
            stopDialog.open()
        } else if (installer.installState === "stopping") {
            page = installPage
        }
    }
    function confirmStop() {
        stopDialog.close()
        installer.stopInstall()
    }
    // After an installation that did not finish: check the disks again (it may have left
    // something, or freed something) and choose again.
    function backToDisk() {
        installer.resetInstall()
        eraseConfirmed = false
        installer.startProbe()
        page = diskPage
    }
    function quitApp() {
        if (installer.installing) askStop()
        else Qt.quit()
    }
    onClosing: function (close) {
        if (installer.installing) {
            close.accepted = false
            askStop()
        }
    }
    Shortcut {
        sequence: "Escape"
        enabled: installer.installState === "running" && !stopDialog.visible && !notice.visible && !leftoverDialog.visible
        onActivated: app.askStop()
    }

    Connections {
        target: installer
        function onInstallStateChanged() {
            var s = installer.installState
            // (the question is about a running installation: it is moot once that ended or is stopping)
            if (s !== "running") stopDialog.close()
            if (s === "running" || s === "stopping") page = installPage
            else if (s === "done" || s === "failed") page = donePage
            if (s === "failed") eraseConfirmed = false
        }
        function onNotice(text) { notice.show("Notice", text) }
        function onStopAsked() { app.askStop() }
        // an installation that stopped without a trace of an end: offer to clear up
        function onLeftoverChanged() {
            var disk = (installer.leftover || ({})).disk || ""
            if (disk !== "") {
                leftoverDialog.disk = disk
                leftoverDialog.open()
            } else {
                leftoverDialog.close()
            }
        }
    }

    // (an installation that is running already is followed; else the probe)
    Component.onCompleted: {
        installer.startup()
        installer.checkNetwork()
    }

    Backdrop { anchors.fill: parent }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        TopBar { Layout.fillWidth: true }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 0

            SideBar {
                Layout.fillHeight: true
                Layout.preferredWidth: 270
            }

            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 0

                StackLayout {
                    id: stack
                    currentIndex: app.page
                    Layout.fillWidth: true
                    Layout.fillHeight: true

                    WelcomePage {}
                    KeyboardPage {}
                    NetworkPage {}
                    ComputerPage {}
                    DiskPage {}
                    LocationPage {}
                    AccountPage {}
                    DesktopPage {}
                    SummaryPage {}
                    InstallPage {}
                    DonePage {}
                }

                // the footer: what is missing, and the way on
                Item {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 74
                    visible: app.page > 0 && app.page <= app.summaryPage
                    Rectangle {
                        x: 48
                        width: parent.width - 88
                        height: 1
                        color: app.cInk
                    }
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 48
                        anchors.rightMargin: 40
                        spacing: 18
                        Rectangle {
                            visible: hintLabel.text !== ""
                            Layout.preferredWidth: 7
                            Layout.preferredHeight: 7
                            color: app.cSoft
                        }
                        Label {
                            id: hintLabel
                            Layout.fillWidth: true
                            text: app.currentPage && app.currentPage.hint ? app.currentPage.hint : ""
                            color: app.cSoft
                            font.pixelSize: 14
                            elide: Text.ElideRight
                        }
                        LButton {
                            text: "Back"
                            onClicked: app.back()
                        }
                        LButton {
                            text: app.page === app.summaryPage ? "Install now" : "Next"
                            kind: app.page === app.summaryPage && app.installMode === "erase" ? "danger" : "primary"
                            enabled: app.currentPage ? app.currentPage.ready : false
                            onClicked: app.next()
                        }
                    }
                }
            }
        }
    }

    // "Stop the installation?": Keep installing is the default.
    Popup {
        id: stopDialog
        anchors.centerIn: Overlay.overlay
        width: Math.min(600, app.width - 120)
        modal: true
        padding: 0
        closePolicy: Popup.CloseOnEscape
        Overlay.modal: Rectangle { color: Qt.rgba(0.27, 0.25, 0.22, 0.45) }
        background: Item {}
        onOpened: keepButton.forceActiveFocus()
        contentItem: Panel {
            title: "Stop the installation?"
            accent: app.cSignal
            ColumnLayout {
                width: parent.width
                spacing: 18
                Label {
                    Layout.fillWidth: true
                    text: "The installation is still working. " + installer.stopWording
                    color: app.cInk
                    wrapMode: Text.Wrap
                    font.pixelSize: 15
                    lineHeight: 1.15
                }
                RowLayout {
                    Layout.alignment: Qt.AlignRight
                    spacing: 14
                    LButton {
                        text: "Stop"
                        onClicked: app.confirmStop()
                    }
                    LButton {
                        id: keepButton
                        text: "Keep installing"
                        kind: "primary"
                        focus: true
                        Keys.onReturnPressed: clicked()
                        Keys.onEnterPressed: clicked()
                        onClicked: stopDialog.close()
                    }
                }
            }
        }
    }

    // An installation that was stopped from outside (power lost) left partitions.
    Popup {
        id: leftoverDialog
        property string disk: ""
        anchors.centerIn: Overlay.overlay
        width: Math.min(720, app.width - 100)
        modal: true
        padding: 0
        closePolicy: Popup.CloseOnEscape
        onClosed: installer.clearLeftover()       // (Escape is "Leave it" too)
        Overlay.modal: Rectangle { color: Qt.rgba(0.27, 0.25, 0.22, 0.45) }
        background: Item {}
        contentItem: Panel {
            title: "An earlier installation did not finish"
            accent: app.cOchre
            ColumnLayout {
                width: parent.width
                spacing: 18
                Label {
                    Layout.fillWidth: true
                    text: "The computer was turned off, or the installation was stopped from outside, before it finished. "
                          + "It may have left unfinished partitions on " + leftoverDialog.disk + ". Removing them does not touch "
                          + "anything else on the disk."
                    color: app.cInk
                    wrapMode: Text.Wrap
                    font.pixelSize: 15
                    lineHeight: 1.15
                }
                RowLayout {
                    Layout.alignment: Qt.AlignRight
                    spacing: 14
                    Busy { running: installer.cleanupBusy }
                    LButton {
                        text: "Leave it"
                        enabled: !installer.cleanupBusy
                        onClicked: {
                            installer.clearLeftover()
                            leftoverDialog.close()
                        }
                    }
                    LButton {
                        text: "Remove what the stopped installation left"
                        kind: "primary"
                        // (not while the first look at the disks runs: it may hold the pool open)
                        enabled: !installer.cleanupBusy && !installer.probing
                        onClicked: installer.cleanupDisk(leftoverDialog.disk)
                    }
                }
            }
        }
    }

    // A message that needs an answer before going on.
    Popup {
        id: notice
        property string heading: ""
        property string message: ""
        // (never throws: a notice must always open)
        function text(v) { return v === undefined || v === null ? "" : String(v) }
        function show(h, m) { heading = text(h); message = text(m); open() }
        anchors.centerIn: Overlay.overlay
        width: Math.min(560, app.width - 120)
        modal: true
        padding: 0
        Overlay.modal: Rectangle { color: Qt.rgba(0.27, 0.25, 0.22, 0.45) }
        background: Item {}
        contentItem: Panel {
            title: notice.heading
            accent: app.cSignal
            ColumnLayout {
                width: parent.width
                spacing: 18
                Label {
                    Layout.fillWidth: true
                    text: notice.message
                    color: app.cInk
                    wrapMode: Text.Wrap
                    font.pixelSize: 15
                }
                LButton {
                    Layout.alignment: Qt.AlignRight
                    text: "Understood"
                    kind: "primary"
                    onClicked: notice.close()
                }
            }
        }
    }
}
