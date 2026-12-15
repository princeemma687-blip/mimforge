import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../theme.js" as T
import "../components"

Item {
    property var ctrl
    ColumnLayout {
        anchors.fill: parent; anchors.margins: 24; spacing: 14
        Text { text: "Templates"; color: T.txt; font.pixelSize: 26; font.bold: true }
        Text { text: "Robots you have already built. Open one to review its design, or start a new video analysis in the same task family."; color: T.mut; font.pixelSize: 14; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text {
            visible: ctrl.templates.length === 0
            text: "No completed robots yet — templates appear here after your first build."
            color: T.mut; font.pixelSize: 13
        }
        // The card grid scrolls: without this Flickable, templates below
        // the fold were clipped with no way to reach them.
        Flickable {
            id: tplScroll
            objectName: "templatesScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: width
            contentHeight: flow.height
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
            Flow {
                id: flow
                width: tplScroll.width - 14; spacing: 16
                Repeater {
                    model: ctrl.templates
                    delegate: Card {
                        width: Math.min(320, flow.width); height: 170
                        Column {
                            anchors.fill: parent; anchors.margins: 14; spacing: 6
                            Text { text: modelData.robot; color: T.txt; font.pixelSize: 16; font.bold: true; elide: Text.ElideRight; width: parent.width }
                            Text { text: "Task: " + modelData.task; color: T.mut; font.pixelSize: 13; elide: Text.ElideRight; width: parent.width }
                            Text { text: "From project: " + modelData.title; color: T.mut; font.pixelSize: 12; elide: Text.ElideRight; width: parent.width }
                            Chip { text: "Rating " + modelData.rating.toFixed(1) + "/10"; chipColor: modelData.rating >= 6.5 ? T.ok : T.warn }
                            GlowButton { objectName: "templateOpenBtn"; text: "Open design"; primary: false; onClicked: ctrl.openProject(modelData.id) }
                        }
                    }
                }
            }
        }
    }
}
