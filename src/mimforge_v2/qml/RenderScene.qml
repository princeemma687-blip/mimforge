import QtQuick
import QtQuick.Controls
import "theme.js" as T
import "components"

// Offscreen render harness: the app's real RobotScene (QtQuick3D) driven
// frame-by-frame by backend/render_worker.py to produce blueprint renders.
ApplicationWindow {
    id: win
    width: 960; height: 600
    visible: true
    title: "Mimforge render"
    color: T.bg

    property var pose: ({base_yaw:0, shoulder:45, elbow:-60, wrist:15, gripper:0})
    property var sceneState: ({})
    property string stepTitle: ""
    property string stepLabel: ""

    Column {
        anchors.fill: parent
        RobotScene {
            id: scene
            width: parent.width; height: 540
            robot: job.robot
            pose: win.pose
            sceneState: win.sceneState
            showHint: false
            currentStepTitle: win.stepTitle
        }
        Rectangle {
            width: parent.width; height: 60; color: T.bg2
            Row {
                anchors.fill: parent; anchors.margins: 12; spacing: 12
                Image {
                    source: "../assets/mimforge-logo.svg"
                    width: 44; height: 44
                    sourceSize.width: 88; sourceSize.height: 88
                    fillMode: Image.PreserveAspectFit; smooth: true
                    anchors.verticalCenter: parent.verticalCenter
                }
                Column {
                    anchors.verticalCenter: parent.verticalCenter
                    Text { text: win.stepLabel; color: T.txt; font.pixelSize: 17; font.bold: true }
                    Text { text: (win.sceneState.caption || "Mimforge 3D simulation — robot performing the task"); color: T.cyan; font.pixelSize: 13 }
                }
            }
        }
    }
}
