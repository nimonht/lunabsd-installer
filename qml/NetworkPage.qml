// The installation downloads the newest packages, so it needs the internet:
// connect to Wi-Fi here, or plug in a cable.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

LPage {
    id: page
    title: "Network"
    subtitle: app.distroName + " downloads the newest system and drivers while it installs."
    code: app.stepCode(2)
    ready: installer.online === 1
    hint: installer.online === 1 ? "" : "An internet connection is needed to continue"

    property string chosen: ""
    property string chosenSecurity: ""
    // "Other network...": one that is hidden (it does not show in the list)
    property bool other: false

    onVisibleChanged: {
        if (!visible) return
        if (installer.online !== 1) installer.checkNetwork()
        scanIfNeeded()
    }
    function scanIfNeeded() {
        if (visible && installer.online !== 1 && installer.hasWifiCard && !installer.wifiBusy
                && installer.wifiNetworks.length === 0)
            installer.scanWifi()
    }
    // The computer is looked at while this page is open; the Wi-Fi card may only be known now.
    Connections {
        target: installer
        function onProbeChanged() { page.scanIfNeeded() }
    }
    // Not connected yet: look again every few seconds (a cable, or a phone's USB tethering, plugged in later)
    Timer {
        interval: 5000
        repeat: true
        running: page.visible && installer.online !== 1 && !installer.checkingNetwork && !installer.wifiBusy
        onTriggered: installer.checkNetwork()
    }
    function strength(dbm) {
        return dbm > -50 ? "Strong signal" : dbm > -60 ? "Good signal" : dbm > -70 ? "Fair signal" : "Weak signal"
    }

    ColumnLayout {
        width: parent.width
        spacing: 24

        Panel {
            Layout.fillWidth: true
            title: "Connection"
            RowLayout {
                width: parent.width
                spacing: 14
                Busy {
                    running: installer.checkingNetwork
                }
                Rectangle {
                    visible: !installer.checkingNetwork
                    Layout.preferredWidth: 12
                    Layout.preferredHeight: 12
                    color: installer.online === 1 ? app.cInk : app.cSignal
                }
                Label {
                    Layout.fillWidth: true
                    font.pixelSize: 16
                    color: app.cInk
                    text: installer.checkingNetwork ? "Checking the connection"
                          : installer.online === 1 ? "Connected to the internet"
                          : "Not connected to the internet"
                }
                LButton {
                    text: "Check again"
                    enabled: !installer.checkingNetwork
                    onClicked: installer.checkNetwork()
                }
            }
        }

        Panel {
            visible: installer.online !== 1 && installer.hasWifiCard
            Layout.fillWidth: true
            title: "Wi-Fi networks"
            tag: installer.wifiNetworks.length + " FOUND"
            ColumnLayout {
                width: parent.width
                spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    Layout.bottomMargin: 6
                    Busy { running: installer.wifiBusy }
                    Label {
                        Layout.fillWidth: true
                        text: installer.wifiBusy ? "Searching" : "Choose your network."
                        color: app.cSoft
                    }
                    LButton {
                        text: "Other network..."
                        enabled: !installer.wifiBusy
                        onClicked: {
                            page.other = true
                            page.chosen = ""
                            otherName.field.forceActiveFocus()
                        }
                    }
                    LButton {
                        text: "Search again"
                        enabled: !installer.wifiBusy
                        onClicked: installer.scanWifi()
                    }
                }
                // a network that is hidden (it is not in the list): its name and password
                RowLayout {
                    visible: page.other
                    Layout.fillWidth: true
                    Layout.bottomMargin: 6
                    spacing: 16
                    LField {
                        id: otherName
                        label: "Network name"
                        onAccepted: otherPassword.field.forceActiveFocus()
                    }
                    LField {
                        id: otherPassword
                        label: "Password (empty for an open network)"
                        secret: true
                        onAccepted: otherConnect.clicked()
                    }
                    LButton {
                        id: otherConnect
                        Layout.alignment: Qt.AlignBottom
                        text: "Connect"
                        kind: "primary"
                        enabled: !installer.wifiBusy && otherName.text !== ""
                        onClicked: installer.connectWifi(otherName.text, otherPassword.text)
                    }
                }
                // what Wi-Fi is doing, or why it did not work (above the list: it must be seen)
                Label {
                    visible: text !== ""
                    Layout.fillWidth: true
                    Layout.bottomMargin: 6
                    text: installer.wifiError !== "" ? installer.wifiError : installer.wifiState
                    color: installer.wifiError !== "" ? app.cSignal : app.cInk
                    font.weight: Font.Medium
                    wrapMode: Text.Wrap
                }
                Repeater {
                    model: installer.wifiNetworks
                    delegate: MenuRow {
                        title: modelData.ssid
                        text: page.strength(modelData.signal)
                        tag: modelData.security === "open" ? "OPEN" : "SECURED"
                        checked: page.chosen === modelData.ssid
                        onClicked: {
                            page.other = false
                            page.chosen = modelData.ssid
                            page.chosenSecurity = modelData.security
                            wifiPassword.text = ""
                            if (modelData.security !== "open") wifiPassword.field.forceActiveFocus()
                        }
                    }
                }
                RowLayout {
                    visible: page.chosen !== ""
                    Layout.fillWidth: true
                    Layout.topMargin: 12
                    spacing: 16
                    LField {
                        id: wifiPassword
                        visible: page.chosenSecurity !== "open"
                        label: "Password for " + page.chosen
                        secret: true
                        onAccepted: connectButton.clicked()
                    }
                    LButton {
                        id: connectButton
                        Layout.alignment: Qt.AlignBottom
                        text: "Connect"
                        kind: "primary"
                        enabled: !installer.wifiBusy
                        onClicked: installer.connectWifi(page.chosen, page.chosenSecurity === "open" ? "" : wifiPassword.text)
                    }
                }
                // Which channels Wi-Fi may use depends on the country. The live
                // system finds it from the access points around; not all of
                // them say, and then a network can be missing from the list.
                RowLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: 12
                    spacing: 16
                    Label {
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignBottom
                        wrapMode: Text.Wrap
                        color: app.cSoft
                        text: "Wi-Fi country: " + (installer.wifiCountry !== "" ? installer.wifiCountry : "not known")
                              + ". Your network is missing? Enter your country's two-letter code (DE, JP, US...): the channels Wi-Fi may use depend on it."
                    }
                    LField {
                        id: countryField
                        Layout.fillWidth: false
                        Layout.preferredWidth: 120
                        label: "Country"
                        placeholder: "JP"
                        field.maximumLength: 2
                        onAccepted: if (countryButton.enabled) countryButton.clicked()
                    }
                    LButton {
                        id: countryButton
                        Layout.alignment: Qt.AlignBottom
                        text: "Use"
                        enabled: !installer.wifiBusy && /^[A-Za-z]{2}$/.test(countryField.text)
                        onClicked: installer.setWifiCountry(countryField.text)
                    }
                }
            }
        }

        Panel {
            visible: installer.online !== 1
            Layout.fillWidth: true
            title: "Cable or phone"
            Label {
                width: parent.width
                wrapMode: Text.Wrap
                color: app.cInk
                lineHeight: 1.2
                text: (installer.hasWifiCard ? "" : "No Wi-Fi card with a FreeBSD driver was found. ")
                      + "Plug in a network cable, or connect a phone by USB and turn on USB tethering, then choose Check again."
            }
        }
    }
}
