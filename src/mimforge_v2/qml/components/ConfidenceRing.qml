import QtQuick
import "../theme.js" as T

Item {
    id: root
    property real value: 0   // 0..1
    property string caption: "Confidence"
    width: 120; height: 120
    property real shown: 0
    Behavior on shown { NumberAnimation { duration: 900; easing.type: Easing.OutCubic } }
    onValueChanged: shown = value
    Component.onCompleted: shown = value
    Canvas {
        id: ringCanvas
        anchors.fill: parent
        onPaint: {
            var ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            var cx = width / 2, cy = height / 2, r = Math.min(width, height) / 2 - 8
            ctx.lineWidth = 9
            ctx.strokeStyle = "#12325e"
            ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.stroke()
            ctx.strokeStyle = "#2ee66b"
            ctx.lineCap = "round"
            ctx.beginPath()
            ctx.arc(cx, cy, r, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * root.shown)
            ctx.stroke()
        }
        Connections { target: root; function onShownChanged() { ringCanvas.requestPaint() } }
    }
    Column {
        anchors.centerIn: parent
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: Math.round(root.shown * 1000) / 10 + "%"
            color: T.ok; font.pixelSize: 20; font.bold: true
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: root.caption; color: T.mut; font.pixelSize: 11
        }
    }
}
