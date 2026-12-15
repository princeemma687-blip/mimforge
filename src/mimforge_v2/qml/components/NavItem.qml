import QtQuick
import "../theme.js" as T

Rectangle {
    id: root
    property string text: ""
    property string icon: ""
    property bool active: false
    signal clicked()
    height: 44
    radius: 12
    color: active ? "#0a2a52" : (mouse.containsMouse ? "#0a1a33" : "transparent")
    border.color: active ? T.blue : "transparent"
    border.width: 1
    Behavior on color { ColorAnimation { duration: 150 } }
    Row {
        anchors.verticalCenter: parent.verticalCenter
        x: 14; spacing: 12
        Text { text: root.icon; color: root.active ? T.cyan : T.mut; font.pixelSize: 17 }
        Text { text: root.text; color: root.active ? T.txt : T.mut; font.pixelSize: 14; font.bold: root.active }
    }
    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onWheel: (wheel) => { wheel.accepted = false }
        onClicked: root.clicked()
    }
}
