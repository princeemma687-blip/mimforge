import QtQuick
import "../theme.js" as T

Rectangle {
    id: root
    property string text: ""
    property bool primary: true
    property bool enabledBtn: true
    signal clicked()
    implicitWidth: label.implicitWidth + 36
    implicitHeight: 40
    radius: 12
    opacity: enabledBtn ? 1 : 0.45
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0; color: root.primary ? "#0a84ff" : T.card2 }
        GradientStop { position: 1; color: root.primary ? "#00c2ff" : T.card2 }
    }
    border.color: root.primary ? "#35b6ff" : T.line
    border.width: 1
    scale: mouse.pressed ? 0.97 : (mouse.containsMouse ? 1.03 : 1.0)
    Behavior on scale { NumberAnimation { duration: 120; easing.type: Easing.OutQuad } }
    Text {
        id: label
        anchors.centerIn: parent
        text: root.text
        color: root.primary ? "white" : T.txt
        font.pixelSize: 14
        font.bold: true
    }
    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        enabled: root.enabledBtn
        // Never swallow the wheel: scrolling regions under/around the
        // button must keep receiving wheel events (T2 scroll fix).
        onWheel: (wheel) => { wheel.accepted = false }
        onClicked: root.clicked()
    }
}
