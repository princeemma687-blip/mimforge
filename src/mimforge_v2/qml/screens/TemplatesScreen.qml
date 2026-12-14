import QtQuick
import QtQuick.Controls
import "../theme.js" as T
import "../components"

Item {
    property var ctrl
    Column {
        anchors.fill: parent; anchors.margins: 24; spacing: 14
        Text { text: "Templates"; color: T.txt; font.pixelSize: 26; font.bold: true }
        Text { text: "Robots you have already built. Open one to review its design, or start a new video analysis in the same task family."; color: T.mut; font.pixelSize: 14; wrapMode: Text.Wrap; width: parent.width }
        Text {
            visible: ctrl.templates.length === 0
            text: "No completed robots yet — templates appear here after your first build."
            color: T.mut; font.pixelSize: 13
        }
        Flow {
            width: parent.width; spacing: 16
            Repeater {
                model: ctrl.templates
                delegate: Card {
                    width: 320; height: 170
                    Column {
                        anchors.fill: parent; anchors.margins: 14; spacing: 6
                        Text { text: modelData.robot; color: T.txt; font.pixelSize: 16; font.bold: true; elide: Text.ElideRight; width: parent.width }
                        Text { text: "Task: " + modelData.task; color: T.mut; font.pixelSize: 13 }
                        Text { text: "From project: " + modelData.title; color: T.mut; font.pixelSize: 12 }
                        Chip { text: "Rating " + modelData.rating.toFixed(1) + "/10"; chipColor: modelData.rating >= 6.5 ? T.ok : T.warn }
                        GlowButton { objectName: "templateOpenBtn"; text: "Open design"; primary: false; onClicked: ctrl.openProject(modelData.id) }
                    }
                }
            }
        }
    }
}
