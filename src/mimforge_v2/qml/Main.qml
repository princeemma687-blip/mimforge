import QtQuick
import QtQuick.Controls
import "theme.js" as T
import "components"
import "screens"

ApplicationWindow {
    id: window
    width: 1366; height: 768
    visible: true
    title: "Mimforge"
    color: T.bg

    property string screen: "projects"
    property var ctrl: controller

    Connections {
        target: ctrl
        function onNavigate(s) { window.screen = s }
        function onToast(msg) { toastText.text = msg; toast.visible = true; toastTimer.restart() }
        function onRequestSignIn() { signinDialog.open() }
        function onSignInDone() { signinDialog.close() }
    }

    Row {
        anchors.fill: parent
        // sidebar
        Rectangle {
            width: 216; height: parent.height
            color: T.bg2
            border.color: T.line; border.width: 1
            Column {
                anchors.fill: parent; anchors.margins: 16; spacing: 8
                Row {
                    spacing: 10
                    Image {
                        source: "../assets/mimforge-logo.svg"
                        width: 42; height: 42
                        sourceSize.width: 84; sourceSize.height: 84
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                    }
                    Column {
                        Text { text: "Mimforge"; color: T.txt; font.pixelSize: 19; font.bold: true }
                        Text { text: "Build. Simulate. Innovate."; color: T.mut; font.pixelSize: 9 }
                    }
                }
                Item { width: 1; height: 14 }
                NavItem { objectName: "nav-projects"; width: parent.width; text: "Projects"; icon: "▦"; active: window.screen === "projects"; onClicked: window.screen = "projects" }
                NavItem { objectName: "nav-analysis"; width: parent.width; text: "Video Analysis"; icon: "▶"; active: window.screen === "analysis"; onClicked: window.screen = "analysis" }
                NavItem { objectName: "nav-robot"; width: parent.width; text: "Robot & Simulation"; icon: "⬢"; active: window.screen === "robot"; onClicked: window.screen = "robot" }
                NavItem { objectName: "nav-library"; width: parent.width; text: "Library"; icon: "▤"; active: window.screen === "library"; onClicked: window.screen = "library" }
                NavItem { objectName: "nav-templates"; width: parent.width; text: "Templates"; icon: "❏"; active: window.screen === "templates"; onClicked: window.screen = "templates" }
                NavItem { objectName: "nav-settings"; width: parent.width; text: "Settings"; icon: "⚙"; active: window.screen === "settings"; onClicked: window.screen = "settings" }
                NavItem { objectName: "nav-help"; width: parent.width; text: "Help"; icon: "?"; active: window.screen === "help"; onClicked: window.screen = "help" }
                Item { width: 1; height: parent.height - 560 }
                Card {
                    width: parent.width; height: 92
                    Column {
                        anchors.fill: parent; anchors.margins: 12; spacing: 3
                        Row {
                            spacing: 8
                            Rectangle {
                                width: 34; height: 34; radius: 17; color: "#0a2a52"; border.color: T.blue
                                Text { anchors.centerIn: parent; text: ctrl.signedIn && ctrl.userEmail ? ctrl.userEmail[0].toUpperCase() : "?"; color: T.cyan; font.bold: true }
                            }
                            Column {
                                Text { text: ctrl.signedIn ? ctrl.userEmail : "Guest"; color: T.txt; font.pixelSize: 12; font.bold: true; elide: Text.ElideRight; width: 120 }
                                Text { text: ctrl.signedIn ? "Robot Builder" : "Sign in to build"; color: T.mut; font.pixelSize: 11 }
                            }
                        }
                        SmallBtn { objectName: "sidebarAuthBtn"; text: ctrl.signedIn ? "Sign out" : "Sign in"; onClicked: ctrl.signedIn ? ctrl.signOut() : signinDialog.open() }
                    }
                }
            }
        }

        // main column
        Column {
            width: parent.width - 216; height: parent.height
            Rectangle {
                width: parent.width; height: 58; color: T.bg2; border.color: T.line; border.width: 1
                Row {
                    anchors.fill: parent; anchors.margins: 14; spacing: 12
                    Text {
                        text: window.screen === "projects" ? "My Projects" : window.screen === "analysis" ? "Video Analysis — " + (ctrl.project.title || "") : window.screen === "robot" ? "Robot Design & Simulation" : window.screen.charAt(0).toUpperCase() + window.screen.slice(1)
                        color: T.txt; font.pixelSize: 17; font.bold: true
                        width: parent.width - 320
                    }
                    Chip { visible: ctrl.busy; text: "Working…"; chipColor: T.blue }
                    Chip { text: ctrl.signedIn ? "Stations connected" : "Sign in for stations"; chipColor: ctrl.signedIn ? T.ok : T.warn }
                }
            }
            Item {
                width: parent.width; height: parent.height - 58 - (flowStrip.visible ? 64 : 0)
                Loader {
                    id: screenLoader
                    anchors.fill: parent
                    source: "screens/" + (window.screen === "projects" ? "ProjectsScreen" : window.screen === "analysis" ? "AnalysisScreen" : window.screen === "robot" ? "RobotScreen" : window.screen === "library" ? "LibraryScreen" : window.screen === "templates" ? "TemplatesScreen" : window.screen === "settings" ? "SettingsScreen" : "HelpScreen") + ".qml"
                    onLoaded: { item.ctrl = ctrl; item.opacity = 0; fadeIn.restart() }
                    NumberAnimation { id: fadeIn; target: screenLoader.item; property: "opacity"; from: 0; to: 1; duration: 260 }
                }
            }
            // flow strip
            Rectangle {
                id: flowStrip
                width: parent.width; height: 64
                visible: ctrl.stage >= 0
                color: T.bg2; border.color: T.line; border.width: 1
                Row {
                    anchors.centerIn: parent; spacing: 10
                    Repeater {
                        model: ctrl.stages
                        delegate: Row {
                            spacing: 8
                            Rectangle {
                                width: 26; height: 26; radius: 13
                                color: index < ctrl.stage || (index === ctrl.stage && !ctrl.busy && ctrl.stage >= 0) ? T.ok : (index === ctrl.stage ? T.blue : T.line)
                                Text { anchors.centerIn: parent; text: index < ctrl.stage ? "✓" : (index + 1); color: "white"; font.pixelSize: 12; font.bold: true }
                            }
                            Text { anchors.verticalCenter: parent.verticalCenter; text: modelData; color: index === ctrl.stage ? T.txt : T.mut; font.pixelSize: 12; font.bold: index === ctrl.stage }
                            Text { anchors.verticalCenter: parent.verticalCenter; text: index < ctrl.stages.length - 1 ? "→" : ""; color: T.mut }
                        }
                    }
                }
                Text {
                    anchors.bottom: parent.bottom; anchors.horizontalCenter: parent.horizontalCenter; anchors.bottomMargin: 4
                    text: ctrl.stageDetail; color: T.mut; font.pixelSize: 11
                }
            }
        }
    }

    // sign-in dialog
    Dialog {
        id: signinDialog
        modal: true
        anchors.centerIn: parent
        width: 420
        background: Rectangle { color: T.card; radius: 18; border.color: T.line }
        Column {
            width: parent.width; spacing: 12
            Image {
                source: "../assets/mimforge-logo.svg"
                width: 64; height: 64
                sourceSize.width: 128; sourceSize.height: 128
                fillMode: Image.PreserveAspectFit; smooth: true
                anchors.horizontalCenter: parent.horizontalCenter
            }
            Text { text: "Welcome Back"; color: T.txt; font.pixelSize: 24; font.bold: true; anchors.horizontalCenter: parent.horizontalCenter }
            Text { text: "Continue your journey with Mimforge"; color: T.mut; font.pixelSize: 13; anchors.horizontalCenter: parent.horizontalCenter }
            TextField {
                id: emailField; objectName: "emailField"; width: parent.width; height: 44
                placeholderText: "Email"; color: T.txt; placeholderTextColor: T.mut
                background: Rectangle { color: T.card2; radius: 10; border.color: T.line }
            }
            TextField {
                id: passField; objectName: "passField"; width: parent.width; height: 44
                placeholderText: "Password"; echoMode: TextInput.Password; color: T.txt; placeholderTextColor: T.mut
                background: Rectangle { color: T.card2; radius: 10; border.color: T.line }
            }
            GlowButton {
                objectName: "signInBtn"
                width: parent.width; text: ctrl.busy ? "Signing in…" : "Sign In"
                enabledBtn: !ctrl.busy && emailField.text.trim().length > 0 && passField.text.length > 0
                onClicked: ctrl.signIn(emailField.text, passField.text)
            }
            GlowButton {
                objectName: "signInCancelBtn"
                width: parent.width; text: "Cancel"; primary: false
                onClicked: signinDialog.close()
            }
            Text { text: "Your account runs the design stations. Analysis sends sampled frames only."; color: T.mut; font.pixelSize: 11; wrapMode: Text.Wrap; width: parent.width }
        }
    }

    // toast
    Rectangle {
        id: toast
        visible: false
        anchors.bottom: parent.bottom; anchors.horizontalCenter: parent.horizontalCenter; anchors.bottomMargin: 80
        width: Math.min(toastText.implicitWidth + 36, 720); height: 44; radius: 12
        color: "#0a2a52"; border.color: T.cyan; border.width: 1
        Text { id: toastText; anchors.centerIn: parent; color: T.txt; font.pixelSize: 13; width: parent.width - 30; elide: Text.ElideRight; horizontalAlignment: Text.AlignHCenter }
        Timer { id: toastTimer; interval: 5000; onTriggered: toast.visible = false }
    }
}
