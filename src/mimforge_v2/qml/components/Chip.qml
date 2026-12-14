import QtQuick
import "../theme.js" as T

Rectangle {
    property string text: ""
    property color chipColor: T.ok
    implicitWidth: label.implicitWidth + 20
    implicitHeight: 24
    radius: 12
    color: Qt.rgba(chipColor.r, chipColor.g, chipColor.b, 0.14)
    border.color: chipColor
    border.width: 1
    Text {
        id: label
        anchors.centerIn: parent
        text: parent.text
        color: parent.chipColor
        font.pixelSize: 11
        font.bold: true
    }
}
