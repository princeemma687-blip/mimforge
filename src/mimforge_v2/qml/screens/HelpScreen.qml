import QtQuick
import QtQuick.Controls
import "../theme.js" as T
import "../components"

Item {
    property var ctrl
    Flickable {
        id: helpScroll
        objectName: "helpScroll"
        anchors.fill: parent; anchors.margins: 24
        clip: true
        contentWidth: width
        contentHeight: col.height
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
        Column {
            id: col; width: helpScroll.width - 14; spacing: 14
            Text { text: "Help"; color: T.txt; font.pixelSize: 26; font.bold: true }
            Card {
                width: parent.width; height: howCol.implicitHeight + 32
                Column {
                    id: howCol
                    anchors.fill: parent; anchors.margins: 16; spacing: 6
                    Text { text: "How Mimforge works"; color: T.cyan; font.pixelSize: 16; font.bold: true }
                    Text { text: "1. Create a project and import a video of a person performing a task.\n2. Analyze Video: the analysis station identifies the task, its steps and cause → effect per action.\n3. Approve, edit or decline steps. Fitted steps (proposed fills for gaps) join only with your approval and stay labelled fitted.\n4. Build Robot: the design station creates a task-shaped robot — station, arm, end effector, motions — and rates its own blueprint draft, correcting below 6.5/10.\n5. Watch the 3D simulation, read the engineering blueprint, then export the HTML blueprint + QNX control package."; color: T.txt; font.pixelSize: 13; wrapMode: Text.Wrap; width: parent.width }
                }
            }
            Card {
                width: parent.width; height: nofailCol.implicitHeight + 32
                Column {
                    id: nofailCol
                    anchors.fill: parent; anchors.margins: 16; spacing: 6
                    Text { text: "The no-fail rule"; color: T.cyan; font.pixelSize: 16; font.bold: true }
                    Text { text: "Every video gets an answer. Steps recovered from the video are labelled recovered. Anything the video cannot identify is either marked not identified or proposed as a fitted step for teacher approval — never silently invented and never presented as recovered."; color: T.txt; font.pixelSize: 13; wrapMode: Text.Wrap; width: parent.width }
                }
            }
            Card {
                width: parent.width; height: qnxCol.implicitHeight + 32
                Column {
                    id: qnxCol
                    anchors.fill: parent; anchors.margins: 16; spacing: 6
                    Text { text: "QNX control package"; color: T.cyan; font.pixelSize: 16; font.bold: true }
                    Text { text: "Exports include a QNX 8.0 control package generated from your robot spec: a machine controller and an independent safety monitor running as two processes. The monitor expects a heartbeat every 100 ms and latches a stop if it is lost. The motion table in the package is the same one the 3D simulation performs."; color: T.txt; font.pixelSize: 13; wrapMode: Text.Wrap; width: parent.width }
                }
            }
            Card {
                width: parent.width; height: scrollCol.implicitHeight + 32
                Column {
                    id: scrollCol
                    anchors.fill: parent; anchors.margins: 16; spacing: 6
                    Text { text: "Scrolling and the 3D view"; color: T.cyan; font.pixelSize: 16; font.bold: true }
                    Text { text: "Every list and side panel scrolls on its own — use the mouse wheel or drag, and the scrollbar on the right of each panel shows where you are. In the 3D view, drag to orbit the camera and use the wheel to zoom. The blueprint page scrolls with the wheel like a web page."; color: T.txt; font.pixelSize: 13; wrapMode: Text.Wrap; width: parent.width }
                }
            }
        }
    }
}
