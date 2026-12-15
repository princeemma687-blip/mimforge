import QtQuick
import "../theme.js" as T

Rectangle {
    property string text: ""
    signal clicked()
    implicitWidth: label.implicitWidth + 18
    implicitHeight: 26
    radius: 8
    color: mouse.containsMouse ? "#12325e" : T.card
    border.color: T.line; border.width: 1
    scale: mouse.pressed ? 0.95 : 1.0
    Behavior on scale { NumberAnimation { duration: 100 } }
    Text { id: label; anchors.centerIn: parent; text: parent.text; color: T.txt; font.pixelSize: 11; font.bold: true }
    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        // Never swallow the wheel: list regions under the button must
        // keep scrolling (T2 scroll fix).
        onWheel: (wheel) => { wheel.accepted = false }
        onClicked: parent.clicked()
    }
}
