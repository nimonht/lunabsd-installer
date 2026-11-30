// Progress while install.sh runs: the share done, the current step, notes
// about the system, and install.sh's own output.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

LPage {
    id: page
    readonly property bool stopping: installer.installState === "stopping"
    // (install.sh cleans up after a problem too: then nobody asked to stop)
    readonly property bool failing: stopping && installer.runCleaning === "failure"
    title: failing ? "Cleaning up" : stopping ? "Stopping" : "Installing"
    subtitle: !stopping ? "Keep the computer on and connected to the internet."
            : failing ? (installer.runMode === "alongside" ? "A problem ended the installation: removing the partitions it made..."
                         : "A problem ended the installation: cleaning up...")
            : installer.runMode === "alongside" ? "Stopping: removing the partitions it made..."
            : installer.runMode === "erase" ? "Stopping: the disk stays erased..."
            : "Stopping..."
    code: failing ? "CLEANING UP" : stopping ? "STOPPING" : "IN PROGRESS"
    scroll: false
    ready: false

    // for the tests: the log view, and whether it follows new lines
    property alias logFlick: logView.contentItem
    readonly property bool logAtEnd: logView.atEnd
    property bool fullLog: false
    property int slide: 0
    readonly property var slides: [
        ["Undo for updates", "Every update can be undone: pick the previous boot environment in the boot menu and you are back where you were."],
        ["Your files have versions", "Automatic snapshots keep hourly and daily versions of your files. Deleted something? It is still in a snapshot."],
        ["Drivers, chosen for you", "Graphics, Wi-Fi firmware, CPU microcode and laptop hotkeys are picked from the hardware in this computer."],
        ["Keeping up to date", "Type sysup in a terminal: packages, FreeBSD's patches, and a snapshot before each update."],
        ["When something does not work", "The guides on " + installer.distro.DISTRO_URL.replace("https://", "") + " explain what to do."]
    ]

    Timer {
        interval: 12000
        running: parent.visible
        repeat: true
        onTriggered: slide = (slide + 1) % slides.length
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 24

        Panel {
            Layout.fillWidth: true
            title: "Progress"
            tag: page.stopping ? "STOPPING" : installer.installing ? "RUNNING" : ""
            ColumnLayout {
                width: parent.width
                spacing: 14
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 26
                    Label {
                        text: Math.round(installer.fraction * 100) + "%"
                        color: app.cInk
                        font.family: app.fMono
                        font.pixelSize: 54
                        font.weight: Font.Light
                        Layout.preferredWidth: 150
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        Label {
                            Layout.fillWidth: true
                            text: installer.stepTitle
                            color: app.cInk
                            font.pixelSize: 20
                            font.weight: Font.Medium
                            elide: Text.ElideRight
                        }
                        Label {
                            Layout.fillWidth: true
                            text: installer.stepDetail
                            color: app.cSoft
                            font.family: app.fMono
                            font.pixelSize: 13
                            elide: Text.ElideMiddle
                        }
                    }
                }
                Meter {
                    Layout.fillWidth: true
                    value: installer.fraction
                    active: installer.installing
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 20
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        Label {
                            Layout.fillWidth: true
                            text: "If this window is closed or lost, the installation goes on: open the installer again to see it. "
                                  + "To stop it, choose Stop installation."
                            color: app.cSoft
                            font.pixelSize: 13
                            wrapMode: Text.Wrap
                        }
                        Label {
                            visible: installer.quietMinutes >= 2 && !page.stopping
                            Layout.fillWidth: true
                            text: "No new output for " + installer.quietMinutes + " min. Some steps are quiet for a long time; "
                                  + "this is only worth a look when it lasts more than 15 minutes."
                            color: installer.quietMinutes >= 15 ? app.cSignal : app.cSoft
                            font.pixelSize: 13
                            wrapMode: Text.Wrap
                        }
                    }
                    LButton {
                        text: "Stop installation"
                        enabled: installer.installState === "running"
                        onClicked: app.askStop()
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 26

            Panel {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 4
                title: "Notes"
                tag: (slide + 1) + " / " + slides.length
                ColumnLayout {
                    anchors.fill: parent
                    spacing: 12
                    Item { Layout.fillHeight: true }
                    Image {
                        source: installer.logoUrl
                        sourceSize.width: 48
                        sourceSize.height: 48
                        Layout.preferredWidth: 48
                        Layout.preferredHeight: 48
                    }
                    Label {
                        Layout.fillWidth: true
                        text: slides[slide][0]
                        color: app.cInk
                        font.pixelSize: 22
                        font.weight: Font.Light
                        font.letterSpacing: 1
                        wrapMode: Text.Wrap
                    }
                    Label {
                        Layout.fillWidth: true
                        text: slides[slide][1]
                        color: app.cSoft
                        wrapMode: Text.Wrap
                        lineHeight: 1.25
                    }
                    Item { Layout.fillHeight: true }
                    Row {
                        spacing: 6
                        Repeater {
                            model: slides.length
                            Rectangle {
                                width: 8
                                height: 8
                                color: index === slide ? app.cInk : "transparent"
                                border.width: 1
                                border.color: app.cInk
                            }
                        }
                    }
                }
            }
            Panel {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 5
                title: "Log"
                tag: page.fullLog ? "EVERYTHING" : "THE END"
                padding: 10
                ColumnLayout {
                    anchors.fill: parent
                    spacing: 8
                    ScrollView {
                        id: logView
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        ScrollBar.vertical: LScrollBar {}
                        // New lines move the view only when its end was in view (a
                        // person who scrolled up to read stays where they are).
                        property real lastContent: 0
                        property real lastView: 0
                        readonly property bool atEnd: contentItem.contentY >= contentItem.contentHeight - contentItem.height - 8
                        function toEnd() {
                            var f = contentItem
                            f.contentY = Math.max(0, f.contentHeight - f.height)
                        }
                        function follow() {
                            var f = contentItem
                            if (f.contentY >= lastContent - lastView - 8) toEnd()
                            lastContent = f.contentHeight
                            lastView = f.height
                        }
                        Connections {
                            target: logView.contentItem
                            function onContentHeightChanged() { logView.follow() }
                            function onHeightChanged() { logView.follow() }
                        }
                        // (a TextEdit, not a TextArea: a TextArea moves the view to its cursor
                        // whenever the text is replaced, which would undo the above)
                        TextEdit {
                            readOnly: true
                            selectByMouse: true
                            leftPadding: 10
                            topPadding: 4
                            text: page.fullLog ? installer.fullLogText : installer.logText
                            font.family: app.fMono
                            font.pixelSize: 12
                            color: app.cInk
                            wrapMode: TextEdit.NoWrap
                            selectionColor: app.cInk
                            selectedTextColor: app.cPaper
                        }
                    }
                    LButton {
                        implicitHeight: 34
                        text: page.fullLog ? "Show only the end" : "Show everything so far"
                        onClicked: {
                            page.fullLog = !page.fullLog
                            Qt.callLater(logView.toEnd)
                        }
                    }
                }
            }
        }
    }
}
