// The end: restart into the new system, or what went wrong and what to do.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

LPage {
    id: page
    title: app.installOk ? "Installed" : "Not finished"
    // (what became of the disk: from the status of the run, worked out by Python)
    subtitle: app.installOk ? app.distroName + " is installed. Remove the USB stick, then restart the computer."
                            : installer.resultCleanup
    code: app.installOk ? "COMPLETE" : "STOPPED"
    scroll: false
    ready: false
    property bool fullLog: false

    // (worked out by Python when the installation ended: installer.resultMok, resultDetails)
    readonly property string mok: app.installOk ? installer.resultMok : ""

    ColumnLayout {
        anchors.fill: parent
        spacing: 24

        // Secure Boot: the one thing to do at the first start, step by step
        Panel {
            visible: mok !== ""
            Layout.fillWidth: true
            title: "At the first start: confirm the key"
            tag: "SECURE BOOT"
            RowLayout {
                width: parent.width
                spacing: 28
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: app.cInk
                        lineHeight: 1.2
                        text: "Once, a blue screen says \u201cPress any key to perform MOK management\u201d. "
                              + "Secure Boot then stays on."
                    }
                    Repeater {
                        model: ["Press any key", "Choose Enroll MOK, then Continue, then Yes",
                                "Type the code and press Enter", "Choose Reboot"]
                        delegate: RowLayout {
                            spacing: 12
                            Label {
                                text: "0" + (index + 1)
                                color: app.cSoft
                                font.family: app.fMono
                                font.pixelSize: 12
                            }
                            Label {
                                text: modelData
                                color: app.cInk
                            }
                        }
                    }
                }
                Rectangle {
                    Layout.alignment: Qt.AlignVCenter
                    implicitWidth: codeText.implicitWidth + 44
                    implicitHeight: codeText.implicitHeight + 28
                    color: app.cInk
                    Label {
                        id: codeText
                        anchors.centerIn: parent
                        text: mok.substr(0, 4) + " " + mok.substr(4)
                        color: app.cPaper
                        font.family: app.fMono
                        font.pixelSize: 30
                        font.letterSpacing: 4
                    }
                    Label {
                        anchors.top: parent.bottom
                        anchors.topMargin: 6
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: "TYPE WITHOUT THE SPACE"
                        color: app.cSoft
                        font.pixelSize: 10
                        font.letterSpacing: 1.6
                    }
                }
            }
        }

        Panel {
            Layout.fillWidth: true
            Layout.fillHeight: true
            title: app.installOk ? "Where it starts from" : "What happened"
            tag: app.installOk ? "" : (page.fullLog ? "THE LOG" : "THE END OF THE LOG")
            accent: app.installOk ? app.cInk : app.cSignal
            ColumnLayout {
                anchors.fill: parent
                spacing: 10
                Label {
                    visible: !app.installOk
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    color: app.cInk
                    font.weight: Font.Medium
                    lineHeight: 1.15
                    text: installer.resultDetails || "The installation stopped without a message."
                }
                Label {
                    visible: !app.installOk
                    Layout.fillWidth: true
                    color: app.cSoft
                    font.pixelSize: 13
                    elide: Text.ElideMiddle
                    text: "The log is " + installer.logFile + "."
                }
                ScrollView {
                    id: logView
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    ScrollBar.vertical: LScrollBar {}
                    // (what went wrong is at the end of the log)
                    function toEnd() {
                        var f = contentItem
                        f.contentY = Math.max(0, f.contentHeight - f.height)
                    }
                    Connections {
                        target: logView.contentItem
                        function onContentHeightChanged() { if (!app.installOk) logView.toEnd() }
                        function onHeightChanged() { if (!app.installOk) logView.toEnd() }
                    }
                    TextArea {
                        readOnly: true
                        wrapMode: app.installOk ? TextEdit.Wrap : TextEdit.NoWrap
                        color: app.cInk
                        font.family: app.installOk ? app.fSans : app.fMono
                        font.pixelSize: app.installOk ? 15 : 12
                        selectionColor: app.cInk
                        selectedTextColor: app.cPaper
                        background: null
                        text: app.installOk ? (installer.resultDetails || "Nothing else to do: restart, and log in with your account.")
                                            : ((page.fullLog ? installer.resultLogFull : installer.resultLogTail) || "(The log is empty.)")
                    }
                }
                RowLayout {
                    visible: !app.installOk
                    Layout.fillWidth: true
                    spacing: 12
                    LButton {
                        implicitHeight: 34
                        text: page.fullLog ? "Show only the end" : "Show more of the log"
                        onClicked: page.fullLog = !page.fullLog
                    }
                    LButton {
                        implicitHeight: 34
                        text: "Copy log"
                        onClicked: installer.copyLog()
                    }
                    LButton {
                        implicitHeight: 34
                        text: "Save log"
                        onClicked: installer.saveLog()
                    }
                    LButton {
                        implicitHeight: 34
                        text: "Open terminal"
                        onClicked: installer.openTerminal()
                    }
                    Item { Layout.fillWidth: true }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 18
            Item { Layout.fillWidth: true }
            LButton {
                visible: installer.mode === "welcome" || installer.mode === "install"
                text: "Keep trying " + app.distroName
                onClicked: app.quitApp()
            }
            LButton {
                visible: !app.installOk
                text: "Power off"
                onClicked: installer.poweroff()
            }
            LButton {
                visible: !app.installOk
                kind: "primary"
                text: "Back to the disk"
                onClicked: app.backToDisk()
            }
            LButton {
                visible: app.installOk
                kind: "primary"
                text: "Restart now"
                onClicked: installer.reboot()
            }
        }
    }
}
