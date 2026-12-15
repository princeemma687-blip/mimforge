import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../theme.js" as T
import "../components"

Item {
    property var ctrl
    ColumnLayout {
        anchors.fill: parent; anchors.margins: 24; spacing: 14
        Text { text: "Library"; color: T.txt; font.pixelSize: 26; font.bold: true }
        Text { text: "Ready-made practicals to open in simulation, plus exported blueprints and QNX control packages from your projects."; color: T.mut; font.pixelSize: 14; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text {
            visible: ctrl.libraryItems.length === 0
            text: "Nothing here yet. Build a robot, then use Export HTML + QNX on the Blueprint tab."
            color: T.mut; font.pixelSize: 13; wrapMode: Text.Wrap; Layout.fillWidth: true
        }
        Flickable {
            id: libScroll
            objectName: "libraryScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: width
            contentHeight: col.height
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
            Column {
                id: col; width: libScroll.width - 14; spacing: 10
                Repeater {
                    model: ctrl.libraryItems
                    delegate: Card {
                        width: col.width
                        height: modelData.kind === "practical" ? 92 : 74
                        RowLayout {
                            anchors.fill: parent; anchors.margins: 14; spacing: 12
                            Text {
                                text: modelData.kind === "practical" ? "⬢" : (modelData.kind === "blueprint" ? "📘" : "⚙")
                                font.pixelSize: 22
                            }
                            Column {
                                Layout.fillWidth: true
                                spacing: 2
                                Text {
                                    text: modelData.kind === "practical"
                                        ? modelData.project
                                        : modelData.project + " — " + (modelData.kind === "blueprint" ? "Engineering Blueprint (HTML)" : "QNX Control Package")
                                    color: T.txt; font.pixelSize: 14; font.bold: true; elide: Text.ElideRight; width: parent.width
                                }
                                Text {
                                    visible: modelData.kind === "practical"
                                    text: "Task: " + (modelData.task || "") + (modelData.robot ? "  ·  Robot: " + modelData.robot : "") + ((modelData.rating || 0) > 0 ? "  ·  Rating " + Number(modelData.rating).toFixed(1) + "/10" : "  ·  Rating unavailable")
                                    color: T.cyan; font.pixelSize: 12; elide: Text.ElideRight; width: parent.width
                                }
                                Text {
                                    visible: modelData.kind !== "practical"
                                    text: modelData.path; color: T.mut; font.pixelSize: 11; elide: Text.ElideMiddle; width: parent.width
                                }
                            }
                            Chip { text: modelData.exists ? "On disk" : "Missing"; chipColor: modelData.exists ? T.ok : T.bad }
                            GlowButton {
                                objectName: modelData.kind === "practical" ? "practicalOpenBtn" : "libraryOpenBtn"
                                text: modelData.kind === "practical" ? "Open simulation" : (modelData.kind === "blueprint" ? "Open blueprint" : "Open folder")
                                primary: modelData.kind === "practical"
                                enabledBtn: modelData.exists
                                onClicked: modelData.kind === "practical" ? ctrl.openLibraryPractical(modelData.id) : ctrl.openPath(modelData.path)
                            }
                        }
                    }
                }
            }
        }
    }
}
