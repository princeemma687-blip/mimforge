import QtQuick
import QtQuick.Controls
import QtWebEngine
import "../theme.js" as T
import "../components"

Item {
    id: root
    objectName: "robotScreen"
    property var ctrl
    property int tab: 0
    property var robot: ctrl.robot
    property string currentStep: robot.motions && ctrl.simStepIndex >= 0 && robot.motions[ctrl.simStepIndex] ? robot.motions[ctrl.simStepIndex].step : ""

    Column {
        anchors.fill: parent; anchors.margins: 20; spacing: 12
        Row {
            width: parent.width
            Column {
                width: parent.width - 300; spacing: 2
                Text { text: "Robot Design & Simulation — " + (robot.name || ""); color: T.txt; font.pixelSize: 22; font.bold: true; elide: Text.ElideRight; width: parent.width }
                Text {
                    text: robot.source === "app-derived" ? "Spec derived in-app from your approved steps (design station returned no spec)" : "Designed from your approved steps"
                    color: T.mut; font.pixelSize: 12
                }
            }
            Chip { text: "Blueprint rating " + (ctrl.project.rating || 0).toFixed(1) + "/10"; chipColor: (ctrl.project.rating || 0) >= 6.5 ? T.ok : T.warn }
            GlowButton { objectName: "simulateBtn"; text: "▶ Simulate"; onClicked: { root.tab = 0; ctrl.setSimTime(0); ctrl.setSimPlaying(true) } }
        }

        Row {
            spacing: 6
            Repeater {
                model: ["3D View", "Blueprint", "Code", "Control Panel"]
                delegate: Rectangle {
                    objectName: "tabBtn" + index
                    width: tabLabel.implicitWidth + 30; height: 34; radius: 10
                    color: root.tab === index ? "#0a2a52" : T.card
                    border.color: root.tab === index ? T.cyan : T.line; border.width: 1
                    Text { id: tabLabel; anchors.centerIn: parent; text: modelData; color: root.tab === index ? T.txt : T.mut; font.pixelSize: 13; font.bold: root.tab === index }
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.tab = index }
                }
            }
        }

        Item {
            width: parent.width; height: parent.height - 130

            // ---- 3D tab
            Row {
                visible: root.tab === 0
                anchors.fill: parent; spacing: 14
                Card {
                    width: parent.width - 330; height: parent.height
                    Column {
                        anchors.fill: parent; anchors.margins: 10; spacing: 8
                        Item {
                            width: parent.width; height: parent.height - 118
                            RobotScene {
                                id: scene
                                objectName: "robotScene"
                                anchors.fill: parent
                                robot: root.robot
                                pose: ctrl.pose
                                sceneState: ctrl.sceneState
                                currentStepTitle: root.currentStep
                            }
                            Rectangle {
                                anchors.left: parent.left; anchors.top: parent.top; anchors.margins: 12
                                width: Math.min(parent.width - 24, effText.implicitWidth + 26); height: 34; radius: 10
                                color: "#0a1a33"; opacity: 0.94; border.color: T.cyan; border.width: 1
                                visible: (ctrl.sceneState.caption || "") !== ""
                                Text {
                                    id: effText
                                    anchors.centerIn: parent
                                    text: "● " + (ctrl.sceneState.caption || "")
                                    color: T.txt; font.pixelSize: 13; font.bold: true
                                    elide: Text.ElideRight; width: parent.width - 22
                                }
                            }
                        }
                        Row {
                            spacing: 8; width: parent.width
                            SmallBtn { objectName: "restartBtn"; text: "⏮"; onClicked: ctrl.setSimTime(0) }
                            SmallBtn { objectName: "playBtn"; text: ctrl.simPlaying ? "❚❚ Pause" : "▶ Play"; onClicked: ctrl.setSimPlaying(!ctrl.simPlaying) }
                            Text { anchors.verticalCenter: parent.verticalCenter; text: ctrl.simTime.toFixed(1) + "s"; color: T.mut; font.pixelSize: 12 }
                            Slider {
                                objectName: "simSlider"
                                width: parent.width - 240
                                from: 0; to: Math.max(ctrl.simDuration, 0.1); value: ctrl.simTime
                                onMoved: ctrl.setSimTime(value)
                            }
                            Text { anchors.verticalCenter: parent.verticalCenter; text: ctrl.speed.toFixed(1) + "x"; color: T.mut; font.pixelSize: 12 }
                            Slider { objectName: "speedSlider"; width: 70; from: 0.25; to: 2; stepSize: 0.25; value: ctrl.speed; onMoved: ctrl.setSpeed(value) }
                        }
                        // step markers
                        Item {
                            width: parent.width; height: 34
                            Repeater {
                                model: root.robot.motions || []
                                delegate: Item {
                                    objectName: "stepMarker" + index
                                    property real frac: (function() {
                                        var acc = 0
                                        for (var i = 0; i < index; i++) acc += root.robot.motions[i].duration
                                        return ctrl.simDuration > 0 ? acc / ctrl.simDuration : 0
                                    })()
                                    x: Math.min(parent.width * frac, parent.width - 130)
                                    width: 130; height: 34
                                    Column {
                                        Rectangle {
                                            width: 11; height: 11; radius: 6
                                            color: index === ctrl.simStepIndex ? T.cyan : T.card2
                                            border.color: T.cyan; border.width: 1
                                        }
                                        Text { text: (index + 1) + ". " + modelData.step; color: index === ctrl.simStepIndex ? T.cyan : T.mut; font.pixelSize: 10; font.bold: index === ctrl.simStepIndex; width: 128; elide: Text.ElideRight }
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: { ctrl.setSimTime(ctrl.stepStarts[index] + 0.01); ctrl.setSimPlaying(true) }
                                    }
                                }
                            }
                        }
                        Text {
                            text: root.currentStep ? "Now: " + root.currentStep + (robot.motions[ctrl.simStepIndex].causeEffect ? " → " + robot.motions[ctrl.simStepIndex].causeEffect : "") : "Press Simulate to watch the robot perform the task."
                            color: T.txt; font.pixelSize: 13; elide: Text.ElideRight; width: parent.width
                        }
                    }
                }
                Column {
                    width: 316; spacing: 14
                    Card {
                        width: parent.width; height: 190
                        Column {
                            anchors.fill: parent; anchors.margins: 14; spacing: 6
                            Text { text: "Dimensions"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                            Text { text: "Height:  " + (robot.dims ? robot.dims.height_mm : "—") + " mm"; color: T.txt; font.pixelSize: 13 }
                            Text { text: "Reach:  " + (robot.dims ? robot.dims.reach_mm : "—") + " mm"; color: T.txt; font.pixelSize: 13 }
                            Text { text: "Payload (est.):  " + (robot.dims ? robot.dims.payload_kg : "—") + " kg"; color: T.txt; font.pixelSize: 13 }
                            Text { text: "End effector:  " + (robot.effectorType || "").replace("_", " "); color: T.txt; font.pixelSize: 13 }
                            Text { text: "Task progress: " + (ctrl.simDuration > 0 ? Math.round(ctrl.simTime / ctrl.simDuration * 100) : 0) + "%"; color: T.mut; font.pixelSize: 13 }
                            Text { text: "Actions: " + (ctrl.simStepIndex + 1) + " / " + ((robot.motions || []).length); color: T.mut; font.pixelSize: 13 }
                        }
                    }
                    Card {
                        width: parent.width; height: 200
                        Column {
                            anchors.fill: parent; anchors.margins: 14; spacing: 6
                            Text { text: "Motion Path (top view)"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                            Canvas {
                                id: pathCanvas
                                width: parent.width; height: 140
                                onPaint: {
                                    var ctx = getContext("2d")
                                    ctx.clearRect(0, 0, width, height)
                                    var pts = robot.motionPath || []
                                    if (pts.length < 2) return
                                    var minX = 1e9, maxX = -1e9, minZ = 1e9, maxZ = -1e9
                                    for (var i = 0; i < pts.length; i++) {
                                        minX = Math.min(minX, pts[i].x); maxX = Math.max(maxX, pts[i].x)
                                        minZ = Math.min(minZ, pts[i].z); maxZ = Math.max(maxZ, pts[i].z)
                                    }
                                    var sx = width / Math.max(maxX - minX, 1), sz = height / Math.max(maxZ - minZ, 1)
                                    ctx.strokeStyle = "#00e5ff"; ctx.lineWidth = 2; ctx.beginPath()
                                    for (var j = 0; j < pts.length; j++) {
                                        var x = (pts[j].x - minX) * sx, y = (pts[j].z - minZ) * sz
                                        if (j === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
                                    }
                                    ctx.stroke()
                                    var cur = Math.floor((ctrl.simDuration > 0 ? ctrl.simTime / ctrl.simDuration : 0) * (pts.length - 1))
                                    ctx.fillStyle = "#2ee66b"; ctx.beginPath()
                                    ctx.arc((pts[cur].x - minX) * sx, (pts[cur].z - minZ) * sz, 4, 0, Math.PI * 2); ctx.fill()
                                }
                                Connections { target: ctrl; function onChanged() { pathCanvas.requestPaint() } }
                            }
                        }
                    }
                    Card {
                        width: parent.width; height: 150
                        Column {
                            anchors.fill: parent; anchors.margins: 14; spacing: 5
                            Text { text: "Safety Limits"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                            Text { text: "Max tool speed: " + (robot.safety ? robot.safety.max_tool_speed_mm_s : "—") + " mm/s"; color: T.txt; font.pixelSize: 13 }
                            Text { text: robot.safety ? robot.safety.estop : ""; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                            Text { text: "QNX two-process supervision: monitor heartbeats the controller every 100 ms; loss latches a stop."; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                        }
                    }
                }
            }

            // ---- Blueprint tab
            Row {
                visible: root.tab === 1
                anchors.fill: parent; spacing: 14
                Card {
                    width: parent.width - 330; height: parent.height
                    WebEngineView {
                        objectName: "blueprintView"
                        anchors.fill: parent; anchors.margins: 8
                        url: ctrl.blueprintUrl
                        backgroundColor: T.bg
                    }
                }
                Column {
                    width: 316; spacing: 14
                    Card {
                        width: parent.width; height: 210
                        Column {
                            anchors.fill: parent; anchors.margins: 14; spacing: 6
                            Text { text: "Design Overview"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                            Text { text: robot.summary || ""; color: T.txt; font.pixelSize: 13; wrapMode: Text.Wrap; width: parent.width }
                            Text { text: "Recovered evidence alignment: " + ctrl.steps.filter(s => s.included && !s.fitted).length + "/" + ctrl.steps.filter(s => s.included).length + " steps recovered"; color: T.mut; font.pixelSize: 12 }
                            Text { text: "Rating: " + (ctrl.project.rating || 0).toFixed(1) + "/10"; color: T.mut; font.pixelSize: 12 }
                        }
                    }
                    Card {
                        width: parent.width; height: 170
                        Column {
                            anchors.fill: parent; anchors.margins: 14; spacing: 5
                            Text { text: "Materials & Cost Estimate"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                            Text { text: "Basic:  ₦" + (robot.costs ? robot.costs.tiers.Basic.toLocaleString() : "—"); color: T.txt; font.pixelSize: 13 }
                            Text { text: "Standard:  ₦" + (robot.costs ? robot.costs.tiers.Standard.toLocaleString() : "—"); color: T.txt; font.pixelSize: 13 }
                            Text { text: "Premium:  ₦" + (robot.costs ? robot.costs.tiers.Premium.toLocaleString() : "—"); color: T.txt; font.pixelSize: 13 }
                            Text { text: "Estimates from part masses and Nigerian market rates — confirm before buying."; color: T.mut; font.pixelSize: 11; wrapMode: Text.Wrap; width: parent.width }
                        }
                    }
                    Card {
                        width: parent.width; height: 190
                        Column {
                            anchors.fill: parent; anchors.margins: 14; spacing: 8
                            Text {
                                text: ctrl.project.signoff && ctrl.project.signoff.name ? "✓ Blueprint Ready for Use" : "Blueprint awaiting sign-off"
                                color: ctrl.project.signoff && ctrl.project.signoff.name ? T.ok : T.warn; font.pixelSize: 16; font.bold: true
                            }
                            Text {
                                visible: !!(ctrl.project.signoff && ctrl.project.signoff.name)
                                text: "Signed: " + (ctrl.project.signoff.name || "") + " · " + (ctrl.project.signoff.date || "")
                                color: T.mut; font.pixelSize: 12
                            }
                            Row {
                                spacing: 8
                                GlowButton { objectName: "exportBtn"; text: "Export HTML + QNX"; onClicked: ctrl.exportProject() }
                                GlowButton { objectName: "signoffToggleBtn"; text: "Require Sign-Off"; primary: false; onClicked: signoffRow.visible = !signoffRow.visible }
                            }
                            Row {
                                id: signoffRow
                                visible: false; spacing: 8
                                TextField {
                                    objectName: "signNameField"
                                    id: signName; width: 170; height: 36
                                    placeholderText: "Teacher name"; color: T.txt; placeholderTextColor: T.mut
                                    background: Rectangle { color: T.card2; radius: 10; border.color: T.line }
                                }
                                GlowButton { objectName: "signOffBtn"; text: "Sign off"; onClicked: ctrl.signOff(signName.text) }
                            }
                            Text {
                                text: ctrl.project.exports && ctrl.project.exports.qnx_host_check ? "QNX package host check: " + (ctrl.project.exports.qnx_host_check.ok ? "OK" : "FAILED") : "Export generates the QNX control package from this spec."
                                color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width
                            }
                        }
                    }
                }
            }

            // ---- Code tab
            Card {
                visible: root.tab === 2
                anchors.fill: parent
                Column {
                    anchors.fill: parent; anchors.margins: 14; spacing: 8
                    Text { text: "Machine Code (Python) — the QNX package runs the same motion table in C"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                    Flickable {
                        width: parent.width; height: parent.height - 60
                        contentHeight: codeText.height; clip: true
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                        Text {
                            id: codeText
                            text: robot.codePython || ""
                            color: "#bfe9ff"; font.family: "monospace"; font.pixelSize: 13
                            width: parent.width
                        }
                    }
                    SmallBtn { objectName: "copyCodeBtn"; text: "Copy code"; onClicked: ctrl.copyText(robot.codePython || "") }
                }
            }

            // ---- Control Panel tab
            Row {
                visible: root.tab === 3
                anchors.fill: parent; spacing: 14
                Card {
                    width: parent.width - 330; height: parent.height
                    RobotScene { anchors.fill: parent; anchors.margins: 10; robot: root.robot; pose: ctrl.pose; sceneState: ctrl.sceneState; currentStepTitle: root.currentStep }
                }
                Card {
                    width: 316; height: parent.height
                    Column {
                        anchors.fill: parent; anchors.margins: 14; spacing: 10
                        Text { text: "Control Panel"; color: T.cyan; font.pixelSize: 16; font.bold: true }
                        Row {
                            spacing: 10
                            Text { text: "Auto Mode"; color: T.txt; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
                            Switch { objectName: "autoSwitch"; checked: ctrl.autoMode; onToggled: ctrl.setAutoMode(checked) }
                        }
                        Text { text: ctrl.autoMode ? "Auto: the robot runs the motion program." : "Manual: drag the joint sliders to pose the robot."; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                        Repeater {
                            model: [
                                {j: "base_yaw", l: "Base yaw", mn: -170, mx: 170},
                                {j: "shoulder", l: "Shoulder", mn: -10, mx: 120},
                                {j: "elbow", l: "Elbow", mn: -140, mx: 140},
                                {j: "wrist", l: "Wrist", mn: -120, mx: 120},
                                {j: "gripper", l: "Gripper", mn: 0, mx: 1}
                            ]
                            delegate: Column {
                                width: parent.width; spacing: 2
                                Text { text: modelData.l + ": " + (ctrl.manualPose[modelData.j] || 0).toFixed(modelData.j === "gripper" ? 2 : 0); color: T.txt; font.pixelSize: 12 }
                                Slider {
                                    objectName: "joint-" + modelData.j
                                    width: parent.width
                                    from: modelData.mn; to: modelData.mx
                                    value: ctrl.manualPose[modelData.j] || 0
                                    enabled: !ctrl.autoMode
                                    onMoved: ctrl.setManualJoint(modelData.j, value)
                                }
                            }
                        }
                        GlowButton { objectName: "startRobotBtn"; text: "Start Robot"; onClicked: { ctrl.setAutoMode(true); ctrl.setSimTime(0); ctrl.setSimPlaying(true) } }
                        Text { text: "Safety: joint sliders respect the spec's soft limits; the QNX monitor latches a stop on heartbeat loss."; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                    }
                }
            }
        }
    }
}
