import QtQuick
import QtQuick.Controls
import "../theme.js" as T
import "../components"

Item {
    property var ctrl
    Column {
        anchors.fill: parent; anchors.margins: 24; spacing: 14
        Text { text: "Library"; color: T.txt; font.pixelSize: 26; font.bold: true }
        Text { text: "Exported blueprints and QNX control packages from your projects."; color: T.mut; font.pixelSize: 14 }
        Text {
            visible: ctrl.libraryItems.length === 0
            text: "Nothing exported yet. Build a robot, then use Export HTML + QNX on the Blueprint tab."
            color: T.mut; font.pixelSize: 13
        }
        Flickable {
            width: parent.width; height: parent.height - 120
            contentHeight: col.height; clip: true
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            Column {
                id: col; width: parent.width; spacing: 10
                Repeater {
                    model: ctrl.libraryItems
                    delegate: Card {
                        width: col.width; height: 74
                        Row {
                            anchors.fill: parent; anchors.margins: 14; spacing: 12
                            Text { text: modelData.kind === "blueprint" ? "📘" : "⚙"; font.pixelSize: 22; anchors.verticalCenter: parent.verticalCenter }
                            Column {
                                width: parent.width - 220; anchors.verticalCenter: parent.verticalCenter
                                Text { text: modelData.project + " — " + (modelData.kind === "blueprint" ? "Engineering Blueprint (HTML)" : "QNX Control Package"); color: T.txt; font.pixelSize: 14; font.bold: true }
                                Text { text: modelData.path; color: T.mut; font.pixelSize: 11; elide: Text.ElideMiddle; width: parent.width }
                            }
                            Chip { text: modelData.exists ? "On disk" : "Missing"; chipColor: modelData.exists ? T.ok : T.bad; anchors.verticalCenter: parent.verticalCenter }
                            GlowButton {
                                objectName: "libraryOpenBtn"
                                text: modelData.kind === "blueprint" ? "Open blueprint" : "Open folder"
                                primary: false
                                enabledBtn: modelData.exists
                                anchors.verticalCenter: parent.verticalCenter
                                onClicked: ctrl.openPath(modelData.path)
                            }
                        }
                    }
                }
            }
        }
    }
}
