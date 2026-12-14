import QtQuick
import QtQuick.Controls
import "../theme.js" as T
import "../components"

Item {
    property var ctrl
    Column {
        anchors.fill: parent; anchors.margins: 24; spacing: 16
        Text { text: "Settings"; color: T.txt; font.pixelSize: 26; font.bold: true }
        Card {
            width: parent.width; height: 150
            Column {
                anchors.fill: parent; anchors.margins: 16; spacing: 8
                Text { text: "Account"; color: T.cyan; font.pixelSize: 16; font.bold: true }
                Text { text: ctrl.signedIn ? "Signed in as " + ctrl.userEmail : "Not signed in — analysis and design run through the online stations and need your account."; color: T.txt; font.pixelSize: 13 }
                GlowButton { text: ctrl.signedIn ? "Sign out" : "Sign in"; onClicked: ctrl.signedIn ? ctrl.signOut() : ctrl.askSignIn() }
            }
        }
        Card {
            width: parent.width; height: 170
            Column {
                anchors.fill: parent; anchors.margins: 16; spacing: 8
                Text { text: "Design Stations"; color: T.cyan; font.pixelSize: 16; font.bold: true }
                Text { text: "Worker: " + ctrl.workerUrl; color: T.txt; font.pixelSize: 13 }
                Text { text: "Video analysis, robot design, blueprint rating and correction run as online stations on this Worker. Your videos are sampled into frames on this device; only the sampled frames are sent for analysis."; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                GlowButton { objectName: "healthBtn"; text: "Check station health"; primary: false; onClicked: ctrl.healthCheck() }
            }
        }
        Card {
            width: parent.width; height: 130
            Column {
                anchors.fill: parent; anchors.margins: 16; spacing: 8
                Text { text: "Data"; color: T.cyan; font.pixelSize: 16; font.bold: true }
                Text { text: "Projects folder: " + ctrl.dataDir; color: T.txt; font.pixelSize: 13; elide: Text.ElideMiddle; width: parent.width }
                GlowButton { objectName: "openFolderBtn"; text: "Open projects folder"; primary: false; onClicked: ctrl.openDataDir() }
                Text { text: "Mimforge v2.0.0 · Build. Simulate. Innovate."; color: T.mut; font.pixelSize: 12 }
            }
        }
    }
}
