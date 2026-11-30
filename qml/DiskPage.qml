// Which disk, and how: next to the systems already on it (in its free
// space), or erasing it. Disk encryption, and which system starts first.
// The checks are install.sh's own (--probe): nothing here guesses.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

LPage {
    id: page
    title: "Disk"
    subtitle: "Where " + app.distroName + " goes. Nothing is written until you confirm on the Summary page."
    code: app.stepCode(4)

    readonly property var d: app.selectedDisk
    readonly property var other: d ? (app.probe.other || {})[d.name] : undefined
    readonly property var boot: d ? (app.probe.boot || {})[d.name] : undefined
    // (isAscii: only a clear "no" blocks; the start of the installation checks again)
    readonly property bool passAscii: app.ask("isAscii", pass1.text) !== false
    readonly property bool passOk: !app.encrypt || app.diskUsesLoginPassword
                                    || (pass1.text !== "" && pass1.text === pass2.text && passAscii)
    readonly property bool bigEnough: d !== null && d.gb >= (app.probe.min_gb || 30)
    ready: d !== null && bigEnough && app.installMode !== "" && passOk && !installer.probing
           && installer.probeError === "" && !installer.cleanupBusy
    hint: installer.probing ? "Looking at the disks again"
          : installer.probeError !== "" ? "The check of the disks did not finish: press Try again"
          : installer.cleanupBusy ? "Removing the unfinished installation"
          : d === null ? "Choose a disk"
          : !bigEnough ? "This disk is too small: choose another one"
          : app.installMode === "" ? "Choose how to install"
          : pass1.text === "" && !passOk ? "Type a passphrase for the disk"
          : !passAscii ? "Use letters, digits and simple symbols only in the passphrase"
          : !passOk ? "Type the passphrase twice, the same"
          : ""

    function gb(n) { return n + " GB" }

    onVisibleChanged: {
        if (!visible) {
            installer.dismissCleanup()
            // (the passphrase fields switch the keyboard to US while they have the focus)
            if (app.layout !== "us") installer.setKeyboard(app.layout)
            return
        }
        if (app.disk === "") app.disk = installer.defaultDiskName
        pickMode()
    }
    function pickMode() {
        if (!d) { app.installMode = ""; return }
        if (app.installMode === "alongside" && !d.alongside) app.installMode = ""
        if (app.installMode === "") app.installMode = d.alongside ? "alongside" : (d.contents === "empty" ? "erase" : "")
        if (app.sizeGb < app.probe.min_gb || app.sizeGb > d.free_gb) app.sizeGb = d.free_gb
    }

    ColumnLayout {
        width: parent.width
        spacing: 24

        // The last look at the disks failed (no disk is offered then: what it
        // printed before failing cannot be trusted)
        Panel {
            visible: !installer.probing && installer.probeError !== ""
            Layout.fillWidth: true
            title: "Could not check the disks"
            accent: app.cSignal
            RowLayout {
                width: parent.width
                spacing: 16
                Label {
                    Layout.fillWidth: true
                    text: installer.probeError
                    color: app.cInk
                    wrapMode: Text.Wrap
                }
                LButton {
                    text: "Try again"
                    onClicked: installer.startProbe()
                }
            }
        }

        Panel {
            Layout.fillWidth: true
            title: "Disk"
            tag: (app.probe.disks || []).length + " FOUND"
            padding: 8
            ColumnLayout {
                width: parent.width
                spacing: 6
                Repeater {
                    model: app.probe.disks || []
                    delegate: MenuRow {
                        enabled: modelData.gb >= (app.probe.min_gb || 30)
                        title: modelData.descr
                        tag: (modelData.removable ? "USB  " : "") + modelData.name + "  " + gb(modelData.gb)
                        text: !enabled ? "Too small: at least " + (app.probe.min_gb || 30) + " GB is needed."
                              : "Holds: " + modelData.contents + (modelData.efi !== "" ? ". Starts: " + modelData.efi : "")
                        checked: app.disk === modelData.name
                        onClicked: {
                            app.disk = modelData.name
                            app.installMode = ""
                            page.pickMode()
                        }
                    }
                }
            }
        }

        // What an installation that did not finish left (install.sh --probe says;
        // install.sh --cleanup removes, and checks it all again itself).
        Panel {
            visible: installer.staleDisks.length > 0 || installer.cleanupReport.length > 0 || installer.cleanupBusy
            Layout.fillWidth: true
            title: "Left over from an earlier installation"
            accent: app.cOchre
            ColumnLayout {
                width: parent.width
                spacing: 12
                Label {
                    // (only when something can be removed: partitions that cannot be
                    // checked may be a finished system)
                    visible: installer.staleDisks.some(function(e) { return (e.parts || []).length > 0 })
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    color: app.cInk
                    lineHeight: 1.15
                    text: "An installation of " + app.distroName + " was started on this computer before and never finished. "
                          + "What it left can be removed first; nothing else on the disk is touched."
                }
                Repeater {
                    model: installer.staleDisks
                    delegate: ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Label {
                            visible: (modelData.parts || []).length > 0
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            color: app.cInk
                            text: (modelData.descr || modelData.disk) + " (" + modelData.disk + "): an unfinished installation of "
                                  + modelData.gb + " GB (" + (modelData.parts || []).join(", ") + ")."
                        }
                        LButton {
                            visible: (modelData.parts || []).length > 0
                            text: "Remove the unfinished installation (" + modelData.gb + " GB)"
                            enabled: !installer.cleanupBusy && !installer.probing
                            onClicked: installer.cleanupDisk(modelData.disk)
                        }
                        Label {
                            visible: (modelData.unknown || []).length > 0
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            color: app.cSoft
                            text: (modelData.unknown || []).join(", ") + " on " + modelData.disk + " looks like part of an earlier installation of "
                                  + app.distroName + " that the installer cannot check (encrypted, damaged, made by an older installer, "
                                  + "or a finished system). It is left alone; if you do not need it, the guide's Troubleshooting page "
                                  + "says how to remove it by hand."
                        }
                    }
                }
                RowLayout {
                    visible: installer.cleanupBusy
                    spacing: 12
                    Busy { running: installer.cleanupBusy }
                    Label {
                        text: "Removing it..."
                        color: app.cSoft
                    }
                }
                Repeater {
                    model: installer.cleanupReport
                    delegate: Label {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        text: modelData.text
                        color: modelData.kind === "removed" ? app.cInk : app.cOchre
                    }
                }
            }
        }

        Panel {
            visible: page.d !== null
            Layout.fillWidth: true
            title: "How"
            padding: 8
            ColumnLayout {
                width: parent.width
                spacing: 6
                MenuRow {
                    visible: page.d !== null && page.d.contents !== "empty"
                    enabled: page.d !== null && page.d.alongside
                    title: "Install next to what is on it"
                    tag: page.d && page.d.alongside ? gb(page.d.free_gb) + " FREE" : ""
                    text: !page.d ? "" : page.d.alongside
                          ? "Uses the free space. Windows, Linux and your files stay as they are."
                          : "Not possible: " + page.d.why + "."
                    checked: app.installMode === "alongside"
                    onClicked: app.installMode = "alongside"
                }
                RowLayout {
                    visible: app.installMode === "alongside" && page.d !== null
                    Layout.fillWidth: true
                    Layout.leftMargin: 42
                    Layout.rightMargin: 14
                    Layout.topMargin: 4
                    Layout.bottomMargin: 8
                    spacing: 18
                    Label {
                        text: "Size"
                        color: app.cSoft
                        font.pixelSize: 12
                        font.weight: Font.Medium
                        font.letterSpacing: 2
                        font.capitalization: Font.AllUppercase
                    }
                    LSlider {
                        Layout.fillWidth: true
                        from: app.probe.min_gb || 30
                        to: page.d ? Math.max(page.d.free_gb, from) : 100
                        stepSize: 1
                        value: app.sizeGb
                        onMoved: app.sizeGb = Math.round(value)
                    }
                    Label {
                        text: app.sizeGb + " GB"
                        color: app.cInk
                        font.family: app.fMono
                        font.pixelSize: 16
                        horizontalAlignment: Text.AlignRight
                        Layout.preferredWidth: 80
                    }
                }
                MenuRow {
                    visible: page.d !== null
                    danger: true
                    title: "Erase this disk and install"
                    text: !page.d ? "" : page.d.contents === "empty" ? "The disk is empty."
                          : "Deletes everything on it: " + page.d.contents + "."
                    checked: app.installMode === "erase"
                    onClicked: app.installMode = "erase"
                }
            }
        }

        Panel {
            id: bootPanel
            readonly property bool alongside: app.installMode === "alongside" && page.boot !== undefined
            readonly property bool otherDisk: app.installMode === "erase" && page.other !== undefined
            visible: alongside || otherDisk
            Layout.fillWidth: true
            title: "Starting the computer"
            padding: 8
            ColumnLayout {
                width: parent.width
                spacing: 6
                Label {
                    Layout.fillWidth: true
                    Layout.margins: 10
                    wrapMode: Text.Wrap
                    color: app.cInk
                    lineHeight: 1.2
                    text: bootPanel.otherDisk ? (page.other ? page.other.name + " starts from another disk and is not touched." : "")
                          : bootPanel.alongside ? app.distroName + " can be started from:\n▪  "
                                                  + (installer.bootPlacesByDisk[app.disk] || []).join("\n▪  ") : ""
                }
                MenuRow {
                    compact: true
                    title: "Keep " + (page.boot && page.boot.default !== "" ? page.boot.default
                                      : page.other ? page.other.name : "the current system") + " first"
                    checked: !app.bootFirst
                    onClicked: app.bootFirst = false
                }
                MenuRow {
                    compact: true
                    title: "Start " + app.distroName + " first"
                    checked: app.bootFirst
                    onClicked: app.bootFirst = true
                }
            }
        }

        Panel {
            visible: app.probe.bitlocker === true
            Layout.fillWidth: true
            title: "Windows is encrypted (BitLocker)"
            accent: app.cOchre
            Label {
                width: parent.width
                wrapMode: Text.Wrap
                color: app.cInk
                lineHeight: 1.2
                text: (app.probe.secureboot && app.probe.secureboot.plan === "shim")
                      ? "Secure Boot stays on, so Windows starts as before. Started from " + app.distroName
                        + "'s own menu (key L) it may ask for its 48-digit recovery key: have it ready (aka.ms/myrecoverykey)."
                      : "Because " + app.distroName + " needs Secure Boot switched off, Windows will ask once for its 48-digit "
                        + "recovery key. Have it ready: aka.ms/myrecoverykey"
            }
        }

        Panel {
            visible: page.d !== null
            Layout.fillWidth: true
            title: "Encryption"
            ColumnLayout {
                width: parent.width
                spacing: 14
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 20
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: app.cInk
                        lineHeight: 1.2
                        text: "Recommended for laptops: nobody can read your files without the passphrase, "
                              + "which you type every time the computer starts."
                    }
                    Segmented {
                        model: [{ value: "off", label: "Off" }, { value: "on", label: "On" }]
                        value: app.encrypt ? "on" : "off"
                        onPicked: (v) => app.encrypt = (v === "on")
                    }
                }
                MenuRow {
                    visible: app.encrypt && app.layout === "us"
                    kind: "check"
                    compact: true
                    title: "Use my login password as the passphrase"
                    checked: app.diskUsesLoginPassword
                    onClicked: app.diskUsesLoginPassword = !app.diskUsesLoginPassword
                }
                Label {
                    visible: app.encrypt && app.layout !== "us"
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    color: app.cOchre
                    lineHeight: 1.2
                    text: "When the computer starts, the keyboard is always US English, so the passphrase is typed with that layout. "
                          + "While you type it below, the keyboard switches to US English. Letters, digits and simple symbols only."
                }
                RowLayout {
                    visible: app.encrypt && (!app.diskUsesLoginPassword || app.layout !== "us")
                    Layout.fillWidth: true
                    spacing: 20
                    LField {
                        id: pass1
                        label: "Disk passphrase"
                        secret: true
                        text: installer.demo ? app.passphrase : ""
                        onEdited: app.passphrase = text
                        error: app.encrypt && pass1.text !== "" && !page.passAscii
                               ? "Use letters, digits and simple symbols only (no accents)." : ""
                    }
                    LField {
                        id: pass2
                        label: "The same again"
                        secret: true
                        text: installer.demo ? app.passphrase : ""
                        error: pass2.text !== "" && pass1.text !== pass2.text ? "The two passphrases are not the same." : ""
                    }
                }
            }
        }
    }

    Connections {
        target: pass1.field
        function onActiveFocusChanged() {
            if (app.layout !== "us") installer.setKeyboard(pass1.field.activeFocus ? "us" : app.layout)
        }
    }
    Connections {
        target: pass2.field
        function onActiveFocusChanged() {
            if (app.layout !== "us") installer.setKeyboard(pass2.field.activeFocus ? "us" : app.layout)
        }
    }
    // after the disks were looked at again (a removal, or "Back to the disk")
    Connections {
        target: installer
        function onProbeChanged() { if (page.visible && !installer.probing) Qt.callLater(page.pickMode) }
    }
    Connections {
        target: app
        function onLayoutChanged() {
            if (app.layout !== "us") app.diskUsesLoginPassword = false
        }
    }
}
