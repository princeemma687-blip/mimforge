import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtMultimedia
import "../theme.js" as T
import "../components"

Item {
    id: root
    objectName: "analysisScreen"
    property var ctrl
    property string editingId: ""

    // The FFmpeg backend can swallow the first play() while its
    // engine starts (observed headless: first Play click did
    // nothing, second worked). Retry once so one user click
    // always starts playback.
    Timer {
        id: playRetry
        interval: 500; repeat: true
        property int tries: 0
        onTriggered: {
            if (player.playbackState === MediaPlayer.PlayingState || tries >= 12) {
                stop(); return
            }
            tries++; player.play()
        }
    }
    function togglePlay() {
        if (player.playbackState === MediaPlayer.PlayingState) {
            playRetry.stop(); player.pause()
        } else {
            player.play(); playRetry.tries = 0; playRetry.restart()
        }
    }

    RowLayout {
        anchors.fill: parent; anchors.margins: 20; spacing: 16

        // left: video + summary. Bounded height from the layout, own
        // scrollbar: scrolls independently of the steps list beside it.
        Flickable {
            id: leftScroll
            objectName: "analysisLeftScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredWidth: root.width * 0.52
            clip: true
            contentWidth: width
            contentHeight: leftCol.height
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
            Column {
                id: leftCol
                width: leftScroll.width - 14; spacing: 14
                Card {
                    width: parent.width; height: 330
                    Column {
                        anchors.fill: parent; anchors.margins: 12; spacing: 8
                        Rectangle {
                            width: parent.width; height: 250; radius: 12; color: "black"; clip: true
                            Image {
                                anchors.fill: parent
                                source: ctrl.steps.length > 0 ? ctrl.steps[0].thumb : ""
                                fillMode: Image.PreserveAspectCrop
                                visible: player.playbackState !== MediaPlayer.PlayingState
                            }
                            VideoOutput {
                                id: videoOut
                                anchors.fill: parent
                                fillMode: VideoOutput.PreserveAspectFit
                            }
                            MediaDevices { id: mediaDevices }
                            AudioOutput { id: audioOut }
                            MediaPlayer {
                                id: player
                                videoOutput: videoOut
                                source: ctrl.project.videoUrl || ""
                                // No audio device (headless VM, disabled
                                // audio service): attaching an AudioOutput
                                // makes the first play() silently fail.
                                // Play video-only instead of not playing.
                                audioOutput: mediaDevices.audioOutputs.length > 0 ? audioOut : null
                            }
                            MouseArea {
                                anchors.fill: parent
                                // Click toggles playback; the wheel must
                                // still scroll this column.
                                onWheel: (wheel) => { wheel.accepted = false }
                                onClicked: togglePlay()
                            }
                        }
                        Row {
                            spacing: 10
                            GlowButton { objectName: "videoPlayBtn"; text: player.playbackState === MediaPlayer.PlayingState ? "❚❚ Pause" : "▶ Play"; primary: false; onClicked: togglePlay() }
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: Math.floor(player.position / 1000) + "s / " + Math.floor(player.duration / 1000) + "s"
                                color: T.mut; font.pixelSize: 13
                            }
                        }
                        Slider {
                            objectName: "videoSlider"
                            width: parent.width
                            from: 0; to: Math.max(player.duration, 1); value: player.position
                            onMoved: player.setPosition(value)
                        }
                    }
                }
                // Side-by-side on wide windows; stacked full-width when
                // the column is narrow so the summary text and ring
                // never crush into each other.
                Flow {
                    width: parent.width; spacing: 14
                    Card {
                        width: parent.width < 560 ? parent.width : (parent.width - 14) * 0.52; height: 150
                        Row {
                            anchors.fill: parent; anchors.margins: 14; spacing: 12
                            Flickable {
                                id: summaryScroll
                                objectName: "summaryScroll"
                                width: parent.width - 116; height: parent.height
                                clip: true
                                contentWidth: width
                                contentHeight: summaryCol.height
                                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                                Column {
                                    id: summaryCol
                                    width: summaryScroll.width - 10; spacing: 4
                                    Text { text: "Analysis Summary"; color: T.cyan; font.pixelSize: 14; font.bold: true; wrapMode: Text.Wrap; width: parent.width }
                                    Text { text: "Task: " + (ctrl.project.task || "not identified yet"); color: T.txt; font.pixelSize: 13; wrapMode: Text.Wrap; width: parent.width }
                                    Text { text: "Steps detected: " + ctrl.steps.length; color: T.mut; font.pixelSize: 13 }
                                    Text { text: "Apparatus: " + (ctrl.project.apparatus || []).join(", "); color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                                }
                            }
                            ConfidenceRing { width: 104; height: 104; value: ctrl.project.confidence || 0 }
                        }
                    }
                    Card {
                        width: parent.width < 560 ? parent.width : (parent.width - 14) * 0.48; height: 150
                        Column {
                            anchors.fill: parent; anchors.margins: 14; spacing: 5
                            Text { text: "Cause → Effect Links"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                            Flickable {
                                id: linksScroll
                                objectName: "linksScroll"
                                width: parent.width; height: parent.height - 30
                                clip: true
                                contentWidth: width
                                contentHeight: linksCol.height
                                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                                Column {
                                    id: linksCol
                                    width: linksScroll.width - 10; spacing: 3
                                    Repeater {
                                        model: ctrl.steps
                                        delegate: Text {
                                            visible: modelData.causeEffect !== ""
                                            text: "✓ " + modelData.title + " → " + modelData.causeEffect
                                            color: T.txt; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width
                                        }
                                    }
                                    Text {
                                        visible: ctrl.steps.length === 0
                                        text: "Run the analysis to see cause → effect links."
                                        color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width
                                    }
                                }
                            }
                        }
                    }
                }
                Text {
                    visible: (ctrl.project.cannotIdentify || "") !== ""
                    text: ctrl.project.cannotIdentify
                    color: T.warn; font.pixelSize: 13; wrapMode: Text.Wrap; width: parent.width
                }
                Flow {
                    width: parent.width; spacing: 10
                    GlowButton { objectName: "analyseBtn"; text: ctrl.steps.length ? "↻ Re-analyze" : "Analyze Video"; onClicked: ctrl.analyse() }
                    GlowButton {
                        objectName: "buildBtn"
                        text: "Build Robot →"
                        enabledBtn: ctrl.steps.some(s => s.included)
                        onClicked: ctrl.build()
                    }
                }
                Text {
                    text: "Fitted steps need your approval before they join the build — they are never presented as recovered from the video."
                    color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width
                }
            }
        }

        // right: steps. The list gets the card's remaining height from
        // the layout (never a fixed subtraction), so it always has a
        // bounded viewport and scrolls on its own.
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredWidth: root.width * 0.48
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 14; spacing: 10
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text { text: "Task Steps"; color: T.txt; font.pixelSize: 18; font.bold: true; Layout.fillWidth: true; elide: Text.ElideRight }
                    Chip {
                        text: ctrl.steps.filter(s => s.included).length + "/" + ctrl.steps.length + " confirmed"
                        chipColor: T.blue
                    }
                }
                Text {
                    visible: ctrl.steps.length === 0
                    text: "No steps yet. Press Analyze Video — Mimforge watches the video and lists the task steps with cause → effect."
                    color: T.mut; font.pixelSize: 13; wrapMode: Text.Wrap; Layout.fillWidth: true
                }
                Flickable {
                    id: stepsScroll
                    objectName: "stepsScroll"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    contentWidth: width
                    contentHeight: stepCol.height
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
                    Column {
                        id: stepCol
                        width: stepsScroll.width - 14; spacing: 10
                        Repeater {
                            model: ctrl.steps
                            delegate: Rectangle {
                                id: stepCard
                                width: stepCol.width
                                height: Math.max(108, stepInner.implicitHeight + 20)
                                radius: 12; color: T.card2
                                border.color: modelData.included ? T.ok : (modelData.fitted ? T.warn : T.line)
                                border.width: 1
                                Behavior on height { NumberAnimation { duration: 180 } }
                                Row {
                                    anchors.fill: parent; anchors.margins: 10; spacing: 10
                                    Rectangle {
                                        width: 92; height: 64; radius: 8; color: "#0d1b33"; clip: true
                                        Image { anchors.fill: parent; source: modelData.thumb; fillMode: Image.PreserveAspectCrop }
                                        Text { anchors.bottom: parent.bottom; anchors.left: parent.left; anchors.margins: 4; text: modelData.startS.toFixed(0) + "s"; color: "white"; font.pixelSize: 10 }
                                    }
                                    Column {
                                        id: stepInner
                                        width: parent.width - 110; spacing: 3
                                        Row {
                                            spacing: 8; width: parent.width
                                            Text {
                                                text: (index + 1) + ". " + modelData.title
                                                color: T.txt; font.pixelSize: 14; font.bold: true
                                                elide: Text.ElideRight
                                                width: parent.width - statusChip.width - 8
                                            }
                                            Chip {
                                                id: statusChip
                                                text: modelData.included ? "Confirmed" : (modelData.fitted ? "Fitted — decision needed" : "Pending")
                                                chipColor: modelData.included ? T.ok : (modelData.fitted ? T.warn : T.mut)
                                            }
                                        }
                                        Text { text: modelData.detail; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width; maximumLineCount: 2; elide: Text.ElideRight }
                                        Text {
                                            visible: modelData.causeEffect !== ""
                                            text: "→ " + modelData.causeEffect; color: T.cyan; font.pixelSize: 12; elide: Text.ElideRight; width: parent.width
                                        }
                                        // Buttons wrap instead of running off
                                        // the card edge on narrow windows.
                                        Flow {
                                            spacing: 6; width: parent.width
                                            visible: root.editingId !== modelData.id
                                            SmallBtn { objectName: "stepApproveBtn"; text: "✓ Approve"; onClicked: ctrl.setStepStatus(modelData.id, "approved") }
                                            SmallBtn { objectName: "stepDeclineBtn"; text: "✕ Decline"; onClicked: ctrl.setStepStatus(modelData.id, "declined") }
                                            SmallBtn { objectName: "stepEditBtn"; text: "✎ Edit"; onClicked: root.editingId = modelData.id }
                                            SmallBtn { objectName: "stepUpBtn"; text: "↑"; onClicked: ctrl.moveStep(modelData.id, -1) }
                                            SmallBtn { objectName: "stepDownBtn"; text: "↓"; onClicked: ctrl.moveStep(modelData.id, 1) }
                                            SmallBtn { objectName: "stepDeleteBtn"; text: "🗑"; onClicked: ctrl.deleteStep(modelData.id) }
                                            SmallBtn {
                                                objectName: "approveFitBtn"
                                                visible: modelData.fitted && modelData.fitDecision === ""
                                                text: "Approve fit"; onClicked: ctrl.setFitDecision(modelData.id, "approved")
                                            }
                                            SmallBtn {
                                                objectName: "declineFitBtn"
                                                visible: modelData.fitted && modelData.fitDecision === ""
                                                text: "Decline fit"; onClicked: ctrl.setFitDecision(modelData.id, "declined")
                                            }
                                        }
                                        Column {
                                            visible: root.editingId === modelData.id
                                            width: parent.width; spacing: 5
                                            TextField { id: et; width: parent.width; text: modelData.title; color: T.txt; background: Rectangle { color: T.card; radius: 8; border.color: T.line } }
                                            TextField { id: ed; width: parent.width; text: modelData.detail; color: T.txt; background: Rectangle { color: T.card; radius: 8; border.color: T.line } }
                                            TextField { objectName: "stepEffectField"; id: ee; width: parent.width; text: modelData.causeEffect; color: T.txt; placeholderText: "Cause → effect"; background: Rectangle { color: T.card; radius: 8; border.color: T.line } }
                                            Row {
                                                spacing: 6
                                                SmallBtn { objectName: "stepSaveBtn"; text: "Save"; onClicked: { var sid = modelData.id, t = et.text, d = ed.text, e = ee.text; root.editingId = ""; ctrl.editStep(sid, t, d, e) } }
                                                SmallBtn { objectName: "editCancelBtn"; text: "Cancel"; onClicked: root.editingId = "" }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        // fitted candidates from the design station
                        Repeater {
                            model: ctrl.fittedCandidates
                            delegate: Rectangle {
                                width: stepCol.width; height: 92; radius: 12; color: "#1a1405"
                                border.color: T.warn; border.width: 1
                                Column {
                                    anchors.fill: parent; anchors.margins: 10; spacing: 4
                                    Row {
                                        spacing: 8; width: parent.width
                                        Text {
                                            text: modelData.title; color: T.txt; font.pixelSize: 14; font.bold: true
                                            elide: Text.ElideRight
                                            width: parent.width - fitChip.width - 8
                                        }
                                        Chip { id: fitChip; text: "fitted — teacher approval needed"; chipColor: T.warn }
                                    }
                                    Text { text: modelData.detail; color: T.mut; font.pixelSize: 12; elide: Text.ElideRight; width: parent.width }
                                    Row {
                                        spacing: 6
                                        SmallBtn { objectName: "fitApproveBtn"; text: "Approve fit"; onClicked: ctrl.acceptFitted(modelData.id) }
                                        SmallBtn { objectName: "fitDeclineBtn"; text: "Decline fit"; onClicked: ctrl.declineFitted(modelData.id) }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
