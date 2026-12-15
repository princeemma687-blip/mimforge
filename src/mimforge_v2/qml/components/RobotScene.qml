import QtQuick
import QtQuick3D
import "../theme.js" as T

Item {
    id: root
    property var robot: ({})
    property var pose: ({base_yaw:0, shoulder:45, elbow:-60, wrist:15, gripper:0})
    property string currentStepTitle: ""
    property bool showHint: true
    property var sceneState: ({})
    property bool showWater: (sceneState.effects && sceneState.effects.waterOn) || /rinse|wet|wash/i.test(currentStepTitle)
    readonly property real s: 0.32   // mm -> scene units

    function px(v) { return v * s }
    function objPos(o) { return Qt.vector3d(px(o.position_mm[0]), px(o.position_mm[1]), px(o.position_mm[2])) }
    function st(o) {
        if (sceneState.objects && sceneState.objects[o.name]) return sceneState.objects[o.name]
        return {pos: o.position_mm, foam: 0, clean: 0, wet: false, liquid: 0, held: false, visible: true}
    }
    function stPos(o) { var p = st(o).pos; return Qt.vector3d(px(p[0]), px(p[1]), px(p[2])) }
    function displaced(o) {
        var p = st(o).pos
        return Math.abs(p[0]-o.position_mm[0]) + Math.abs(p[1]-o.position_mm[1]) + Math.abs(p[2]-o.position_mm[2]) > 6
    }
    function nodePos(o) { return o.kind === "plate_stack" ? objPos(o) : stPos(o) }
    function foamOffset(o) {
        if (o.kind !== "plate_stack") return Qt.vector3d(0, 0, 0)
        var p = st(o).pos
        return Qt.vector3d(px(p[0] - o.position_mm[0]), px(p[1] - o.position_mm[1]), px(p[2] - o.position_mm[2]))
    }
    function cleanColor(o) {
        var c = Qt.color(o.color), d = Qt.color("#7a6a55"), f = st(o).clean
        if (o.kind === "sink" || o.kind === "tap" || o.kind === "rack" || o.kind === "sponge" || o.kind === "bottle" || o.kind === "ball" || /ball/i.test(o.name)) return c
        return Qt.rgba(d.r + (c.r-d.r)*f, d.g + (c.g-d.g)*f, d.b + (c.b-d.b)*f, 1)
    }
    function effPos() {
        var p = sceneState.effectorPos
        return p ? Qt.vector3d(px(p[0]), px(p[1]), px(p[2])) : Qt.vector3d(0,0,0)
    }
    function targetObj() {
        var name = sceneState.targetName || ""
        var objs = robot.objects || []
        for (var i = 0; i < objs.length; i++) if (objs[i].name === name) return objs[i]
        return null
    }
    // generic hand tool currently in the gripper (hoe/shovel/rake),
    // as reported by taskfx; sponge/bottle keep their own models
    function heldToolObj() {
        var name = (sceneState.effects && sceneState.effects.heldTool) || ""
        if (!name) return null
        var objs = robot.objects || []
        for (var i = 0; i < objs.length; i++)
            if (objs[i].name === name && objs[i].kind !== "sponge" && objs[i].kind !== "bottle")
                return objs[i]
        return null
    }


    // ---- station-designed parts (robot.parts): rendered as simple
    // primitives on their attach node so the 3D robot visibly carries
    // its designed parts (sponge, pour spout, brackets, ...).
    function partsFor(attach) {
        var out = []
        var parts = root.robot.parts || []
        for (var i = 0; i < parts.length; i++)
            if ((parts[i].attach || "base") === attach) out.push(parts[i])
        return out
    }
    function partSource(part) {
        return part.primitive === "cylinder" ? "#Cylinder"
             : part.primitive === "sphere" ? "#Sphere" : "#Cube"
    }
    function partScale(part) {
        var sz = part.size_mm || [40, 40, 40]
        return Qt.vector3d(Math.max(root.px(sz[0]) / 100, 0.02),
                           Math.max(root.px(sz[1]) / 100, 0.02),
                           Math.max(root.px(sz[2]) / 100, 0.02))
    }
    // Placement within the attach node's local space. Parts carry no
    // position of their own, so spread them deterministically: base
    // parts ring the pedestal, link parts ride along their link offset
    // to the side, effector parts stack at the tool point.
    function partPos(part, idx) {
        var sz = part.size_mm || [40, 40, 40]
        var attach = part.attach || "base"
        if (attach === "base") {
            var ang = idx * 2.39996  // golden angle spread
            return Qt.vector3d(Math.cos(ang) * 40, root.px(sz[1]) / 2 + 2, Math.sin(ang) * 40)
        }
        if (attach === "effector") {
            return Qt.vector3d((idx % 2 === 0 ? 0 : 10), 12 + idx * (root.px(sz[1]) + 3), 0)
        }
        var linkIdx = attach === "link1" ? 0 : attach === "link2" ? 1 : 2
        var linkLen = root.px(root.robot.links ? root.robot.links[linkIdx] : 200)
        var f = 0.3 + 0.22 * (idx % 3)
        return Qt.vector3d(0, linkLen * f, 12 + root.px(sz[2]) / 2)
    }

    View3D {
        id: view
        anchors.fill: parent
        environment: SceneEnvironment {
            clearColor: "#081226"
            backgroundMode: SceneEnvironment.Color
            antialiasingMode: SceneEnvironment.MSAA
            antialiasingQuality: SceneEnvironment.High
            tonemapMode: SceneEnvironment.TonemapModeAces
        }
        PerspectiveCamera {
            id: cam
            objectName: "robotCam"
            property real yaw: 32
            property real pitch: -31
            property real dist: 252
            property var target: Qt.vector3d(0, 30, 6)
            position: Qt.vector3d(target.x + dist * Math.sin(yaw * Math.PI/180) * Math.cos(pitch * Math.PI/180),
                                  target.y - dist * Math.sin(pitch * Math.PI/180),
                                  target.z + dist * Math.cos(yaw * Math.PI/180) * Math.cos(pitch * Math.PI/180))
            eulerRotation.x: pitch
            eulerRotation.y: yaw
        }
        DirectionalLight { eulerRotation.x: -45; eulerRotation.y: -30; brightness: 2.5; shadowMapQuality: Light.ShadowMapQualityHigh; castsShadow: true }
        DirectionalLight { eulerRotation.x: -20; eulerRotation.y: 140; brightness: 0.85; color: "#7fd8ff" }
        PointLight { position: Qt.vector3d(0, 260, 160); brightness: 1.5; color: "#9be9ff" }
        PointLight { position: Qt.vector3d(-10, 150, 60); brightness: 1.6; color: "#fff4e0" }

        // glowing platform disc (mockup feel)
        Model {
            source: "#Cylinder"; scale: Qt.vector3d(3.0, 0.06, 3.0); position: Qt.vector3d(0, -14, 0)
            materials: PrincipledMaterial { baseColor: "#0a1a33"; roughness: 0.4 }
        }
        Model {
            source: "#Cylinder"; scale: Qt.vector3d(3.08, 0.02, 3.08); position: Qt.vector3d(0, -11, 0)
            materials: PrincipledMaterial { baseColor: "#0077aa"; emissiveFactor: Qt.vector3d(0.0, 0.05, 0.12) }
        }
        // bench
        Model {
            source: "#Cube"
            scale: Qt.vector3d(root.px((root.robot.bench ? root.robot.bench.w : 900)) / 100, 0.1, root.px((root.robot.bench ? root.robot.bench.d : 520)) / 100)
            position: Qt.vector3d(0, -5, 0)
            materials: PrincipledMaterial { baseColor: "#1c2735"; roughness: 0.55; metalness: 0.3 }
        }

        // station objects
        Repeater3D {
            model: root.robot.objects || []
            delegate: Node {
                property var stationObj: modelData
                position: root.nodePos(modelData)
                visible: root.st(modelData).visible
                // body (dirty tint washes to clean as the task progresses)
                Model {
                    visible: modelData.kind !== "sink" && modelData.kind !== "rack"
                    source: modelData.kind === "ball" || /ball/i.test(modelData.name) ? "#Sphere" : (modelData.kind === "plate_stack" || modelData.kind === "bowl" || modelData.kind === "cup" || modelData.kind === "pot" ? "#Cylinder" : "#Cube")
                    scale: Qt.vector3d(root.px(modelData.size_mm[0]) / 100, root.px(modelData.size_mm[1]) / 100, root.px(modelData.size_mm[2]) / 100)
                    position: Qt.vector3d(0, root.px(modelData.size_mm[1]) / 2, 0)
                    materials: PrincipledMaterial {
                        baseColor: root.cleanColor(modelData)
                        roughness: root.st(modelData).wet ? 0.12 : 0.35
                        metalness: modelData.kind === "tap" || modelData.kind === "sink" ? 0.7 : 0.1
                    }
                }
                // dust layer on dry ground/floor objects (clears as swept)
                Model {
                    visible: (root.st(modelData).dust || 0) > 0.05 && (modelData.kind === "ground" || modelData.kind === "floor" || /ground|floor|dirt|yard|bank|channel|soil|mud|earth/i.test(modelData.name))
                    source: "#Cube"
                    scale: Qt.vector3d(root.px(modelData.size_mm[0] * 0.92) / 100, 0.02, root.px(modelData.size_mm[2] * 0.92) / 100)
                    position: Qt.vector3d(0, root.px(modelData.size_mm[1]) + 1, 0)
                    materials: PrincipledMaterial {
                        baseColor: "#b59a6a"; roughness: 1.0
                        opacity: 0.15 + 0.55 * (root.st(modelData).dust || 0)
                    }
                }
                // debris gathering at the patch edge as sweeping progresses
                Model {
                    visible: (root.st(modelData).debris || 0) > 0.05 && (modelData.kind === "ground" || modelData.kind === "floor" || /ground|floor|dirt|yard|bank|channel|soil|mud|earth/i.test(modelData.name))
                    source: "#Sphere"
                    scale: Qt.vector3d(0.2 + 0.5 * (root.st(modelData).debris || 0), 0.08 + 0.12 * (root.st(modelData).debris || 0), 0.25)
                    position: Qt.vector3d(root.px(modelData.size_mm[0]) * 0.38, root.px(modelData.size_mm[1]) + 2, 0)
                    materials: PrincipledMaterial { baseColor: "#8a7350"; roughness: 1.0 }
                }
                // foam / suds on the surface while scrubbing (wet tasks only:
                // taskfx never sets foam on dry tasks)
                Repeater3D {
                    model: root.st(modelData).foam > 0.04 ? 9 : 0
                    delegate: Model {
                        source: "#Sphere"
                        scale: Qt.vector3d(0.24 + (index % 3) * 0.07, 0.11, 0.24 + ((index + 1) % 3) * 0.07)
                        position: {
                            var off = root.foamOffset(stationObj)
                            return Qt.vector3d(off.x + ((index * 37) % 41 - 20),
                                               off.y + root.px(stationObj.size_mm[1]) + 2,
                                               off.z + ((index * 53) % 37 - 18))
                        }
                        materials: PrincipledMaterial {
                            baseColor: "#f4fbff"; roughness: 0.9
                            opacity: 0.35 + 0.6 * root.st(stationObj).foam
                        }
                    }
                }
                // liquid level inside vessels
                Model {
                    visible: root.st(modelData).liquid > 0.03 && (modelData.kind === "cup" || modelData.kind === "pot" || modelData.kind === "bowl")
                    source: "#Cylinder"
                    scale: Qt.vector3d(root.px(modelData.size_mm[0] * 0.8) / 100,
                                       Math.max(root.px(modelData.size_mm[1] * 0.8) / 100 * root.st(modelData).liquid, 0.01),
                                       root.px(modelData.size_mm[2] * 0.8) / 100)
                    position: Qt.vector3d(0, root.px(modelData.size_mm[1]) * 0.1 + root.px(modelData.size_mm[1] * 0.8) / 2 * root.st(modelData).liquid, 0)
                    materials: PrincipledMaterial { baseColor: "#b5762a"; roughness: 0.1 }
                }
                // plate stack discs (one plate leaves the stack while it is worked on)
                Repeater3D {
                    model: modelData.kind === "plate_stack" ? (root.displaced(modelData) ? 2 : 3) : 0
                    delegate: Model {
                        source: "#Cylinder"
                        scale: Qt.vector3d(root.px(stationObj.size_mm[0]) / 100, 0.045, root.px(stationObj.size_mm[2]) / 100)
                        position: Qt.vector3d(0, 4 + index * 5, 0)
                        materials: PrincipledMaterial { baseColor: "#eef4f8"; roughness: 0.25 }
                    }
                }
                // bowl inner
                Model {
                    visible: modelData.kind === "bowl"
                    source: "#Cylinder"
                    scale: Qt.vector3d(root.px(modelData.size_mm[0] * 0.78) / 100, 0.03, root.px(modelData.size_mm[2] * 0.78) / 100)
                    position: Qt.vector3d(0, root.px(modelData.size_mm[1]) - 1, 0)
                    materials: PrincipledMaterial { baseColor: "#9fb3c0"; roughness: 0.4 }
                }
                // sink as an open basin (cutaway front wall) so the work inside stays visible
                Node {
                    id: sinkNode
                    visible: modelData.kind === "sink"
                    property real w: root.px(modelData.size_mm[0]); property real h: root.px(modelData.size_mm[1]); property real d: root.px(modelData.size_mm[2])
                    // bottom
                    Model { source: "#Cube"; scale: Qt.vector3d(sinkNode.w/100, 0.05, sinkNode.d/100); position: Qt.vector3d(0, 2, 0)
                        materials: PrincipledMaterial { baseColor: "#93a7ba"; metalness: 0.6; roughness: 0.35 } }
                    // back wall
                    Model { source: "#Cube"; scale: Qt.vector3d(sinkNode.w/100, sinkNode.h/100, 0.04); position: Qt.vector3d(0, sinkNode.h/2, -sinkNode.d/2 + 2)
                        materials: PrincipledMaterial { baseColor: "#a9bccd"; metalness: 0.6; roughness: 0.3 } }
                    // front wall (cutaway, 38% height)
                    Model { source: "#Cube"; scale: Qt.vector3d(sinkNode.w/100, sinkNode.h*0.38/100, 0.04); position: Qt.vector3d(0, sinkNode.h*0.19, sinkNode.d/2 - 2)
                        materials: PrincipledMaterial { baseColor: "#a9bccd"; metalness: 0.6; roughness: 0.3 } }
                    // side walls
                    Model { source: "#Cube"; scale: Qt.vector3d(0.04, sinkNode.h/100, sinkNode.d/100); position: Qt.vector3d(-sinkNode.w/2 + 2, sinkNode.h/2, 0)
                        materials: PrincipledMaterial { baseColor: "#9db2c6"; metalness: 0.6; roughness: 0.3 } }
                    Model { source: "#Cube"; scale: Qt.vector3d(0.04, sinkNode.h/100, sinkNode.d/100); position: Qt.vector3d(sinkNode.w/2 - 2, sinkNode.h/2, 0)
                        materials: PrincipledMaterial { baseColor: "#9db2c6"; metalness: 0.6; roughness: 0.3 } }
                    // water surface inside the basin
                    Model {
                        visible: root.showWater || !!(root.sceneState.objects && Object.keys(root.sceneState.objects).some(k => root.sceneState.objects[k].foam > 0.05))
                        source: "#Cube"; scale: Qt.vector3d(sinkNode.w*0.92/100, 0.015, sinkNode.d*0.9/100); position: Qt.vector3d(0, sinkNode.h*0.42, 0)
                        materials: PrincipledMaterial { baseColor: "#2f7fb8"; opacity: 0.55; roughness: 0.05 }
                    }
                }
                // rack as an open frame (posts + rails) so placed items read clearly
                Node {
                    id: rackNode
                    visible: modelData.kind === "rack"
                    property real w: root.px(modelData.size_mm[0]); property real h: root.px(modelData.size_mm[1]); property real d: root.px(modelData.size_mm[2])
                    Repeater3D {
                        model: 4
                        delegate: Model {
                            source: "#Cube"; scale: Qt.vector3d(0.05, rackNode.h/100, 0.05)
                            position: Qt.vector3d((index % 2 === 0 ? -1 : 1) * (rackNode.w/2 - 3), rackNode.h/2, (index < 2 ? -1 : 1) * (rackNode.d/2 - 3))
                            materials: PrincipledMaterial { baseColor: "#9fb3c0"; metalness: 0.8; roughness: 0.3 }
                        }
                    }
                    Model { source: "#Cube"; scale: Qt.vector3d(rackNode.w/100, 0.04, 0.05); position: Qt.vector3d(0, rackNode.h - 2, -rackNode.d/2 + 3)
                        materials: PrincipledMaterial { baseColor: "#9fb3c0"; metalness: 0.8 } }
                    Model { source: "#Cube"; scale: Qt.vector3d(rackNode.w/100, 0.04, 0.05); position: Qt.vector3d(0, rackNode.h - 2, rackNode.d/2 - 3)
                        materials: PrincipledMaterial { baseColor: "#9fb3c0"; metalness: 0.8 } }
                    Model { source: "#Cube"; scale: Qt.vector3d(rackNode.w*0.96/100, 0.03, rackNode.d*0.9/100); position: Qt.vector3d(0, 3, 0)
                        materials: PrincipledMaterial { baseColor: "#5a6a7a"; metalness: 0.6; roughness: 0.4 } }
                }
                // tap spout + water
                Node {
                    visible: modelData.kind === "tap"
                    Model {
                        source: "#Cylinder"; scale: Qt.vector3d(0.09, 0.5, 0.09)
                        position: Qt.vector3d(0, root.px(modelData.size_mm[1]) + 8, root.px(28))
                        eulerRotation.x: 90
                        materials: PrincipledMaterial { baseColor: "#c8d6e0"; metalness: 0.9; roughness: 0.15 }
                    }
                    Model {
                        visible: root.showWater
                        source: "#Cylinder"; scale: Qt.vector3d(0.13, 0.36, 0.13)
                        position: Qt.vector3d(0, root.px(modelData.size_mm[1]) - 16, root.px(52))
                        materials: PrincipledMaterial { baseColor: "#57c8ff"; opacity: 0.75; roughness: 0.05; emissiveFactor: Qt.vector3d(0.05, 0.25, 0.4) }
                    }
                }
            }
        }

        // the single plate being washed/rinsed/placed (leaves the stack)
        Repeater3D {
            model: root.robot.objects || []
            delegate: Model {
                visible: modelData.kind === "plate_stack" && root.displaced(modelData)
                source: "#Cylinder"
                scale: Qt.vector3d(root.px(modelData.size_mm[0] * 0.92) / 100, 0.05, root.px(modelData.size_mm[2] * 0.92) / 100)
                position: Qt.vector3d(root.px(root.st(modelData).pos[0]),
                                      root.px(root.st(modelData).pos[1]) + 3,
                                      root.px(root.st(modelData).pos[2]))
                materials: PrincipledMaterial { baseColor: root.cleanColor(modelData); roughness: 0.2 }
            }
        }
        // contact ring at the working surface + rinse splash
        Node {
            property var tgt: root.targetObj()
            visible: tgt !== null && root.sceneState.effects && (root.sceneState.effects.contact || "") !== ""
            position: tgt ? Qt.vector3d(root.px(root.st(tgt).pos[0]),
                                        root.px(root.st(tgt).pos[1] + tgt.size_mm[1]) + 2,
                                        root.px(root.st(tgt).pos[2])) : Qt.vector3d(0,0,0)
            Model {
                source: "#Cylinder"; scale: Qt.vector3d(0.46, 0.025, 0.46)
                materials: PrincipledMaterial { baseColor: "#00e5ff"; emissiveFactor: Qt.vector3d(0.15, 0.8, 1.0); opacity: 0.55 }
            }
            Model {
                source: "#Cylinder"; scale: Qt.vector3d(0.05, 0.4, 0.05); position: Qt.vector3d(0, 12, 0)
                materials: PrincipledMaterial { baseColor: "#00e5ff"; emissiveFactor: Qt.vector3d(0.2, 0.9, 1.0); opacity: 0.6 }
            }
            Repeater3D {
                model: root.sceneState.effects && root.sceneState.effects.waterOn ? 6 : 0
                delegate: Model {
                    source: "#Sphere"; scale: Qt.vector3d(0.05, 0.05, 0.05)
                    position: Qt.vector3d((index * 29) % 31 - 15, 3 + (index * 7) % 9, (index * 41) % 27 - 13)
                    materials: PrincipledMaterial { baseColor: "#9be9ff"; opacity: 0.8; roughness: 0.05 }
                }
            }
        }
        // soap / pour droplet streams (bottle or gripper -> target)
        Repeater3D {
            model: root.sceneState.effects && (root.sceneState.effects.soapStream || root.sceneState.effects.pourStream) ? 7 : 0
            delegate: Model {
                property var tgt: root.targetObj()
                property real f: index / 6
                source: "#Sphere"; scale: Qt.vector3d(0.045, 0.07, 0.045)
                position: {
                    var from = root.effPos()
                    var to = tgt ? Qt.vector3d(root.px(root.st(tgt).pos[0]),
                                               root.px(root.st(tgt).pos[1] + tgt.size_mm[1]),
                                               root.px(root.st(tgt).pos[2])) : from
                    return Qt.vector3d(from.x + (to.x - from.x) * f,
                                       from.y + (to.y - from.y) * f - Math.sin(f * Math.PI) * 2,
                                       from.z + (to.z - from.z) * f)
                }
                materials: PrincipledMaterial {
                    baseColor: root.sceneState.effects && root.sceneState.effects.soapStream ? "#bfe9ff" : "#d99a3d"
                    opacity: 0.85; roughness: 0.1
                }
            }
        }
        // steam over hot drinks
        Repeater3D {
            model: root.sceneState.effects && root.sceneState.effects.steam ? 4 : 0
            delegate: Model {
                property var tgt: root.targetObj()
                source: "#Sphere"; scale: Qt.vector3d(0.14, 0.2, 0.14)
                position: tgt ? Qt.vector3d(root.px(root.st(tgt).pos[0]) + (index * 13) % 17 - 8,
                                            root.px(root.st(tgt).pos[1] + tgt.size_mm[1]) + 8 + index * 6,
                                            root.px(root.st(tgt).pos[2])) : Qt.vector3d(0,0,0)
                materials: PrincipledMaterial { baseColor: "#e8f4ff"; opacity: 0.28; roughness: 1 }
            }
        }

        // dust puffs at the brush while dry sweeping; soil puffs at
        // the tool while digging (bigger, browner)
        Repeater3D {
            model: root.sceneState.effects && (root.sceneState.effects.dusting || root.sceneState.effects.digging) ? 8 : 0
            delegate: Model {
                property var tgt: root.targetObj()
                property bool digging: !!(root.sceneState.effects && root.sceneState.effects.digging)
                source: "#Sphere"; scale: Qt.vector3d((digging ? 0.16 : 0.1) + (index % 3) * 0.05, digging ? 0.1 : 0.07, digging ? 0.15 : 0.1)
                position: tgt ? Qt.vector3d(root.px(root.st(tgt).pos[0]) + (index * 31) % 47 - 23,
                                            root.px(root.st(tgt).pos[1] + tgt.size_mm[1]) + 3 + (index * 5) % 8,
                                            root.px(root.st(tgt).pos[2]) + (index * 43) % 39 - 19) : Qt.vector3d(0,0,0)
                materials: PrincipledMaterial { baseColor: digging ? "#a97c50" : "#c9b183"; opacity: 0.55; roughness: 1 }
            }
        }

        // robot arm (base repositions when the spec has a mobile base)
        Node {
            id: baseNode
            position: {
                var off = (root.sceneState.effects && root.sceneState.effects.baseOffset) || [0, 0, 0]
                return root.robot.base ? Qt.vector3d(root.px(root.robot.base[0] + off[0]), 0, root.px(root.robot.base[2] + off[2])) : Qt.vector3d(80, 0, 0)
            }
            // wheeled mobile base platform (visible only for mobile-base robots)
            Model {
                visible: !!(root.sceneState.effects && root.sceneState.effects.mobileBase)
                source: "#Cube"; scale: Qt.vector3d(1.1, 0.16, 1.1); position: Qt.vector3d(0, 4, 0)
                materials: PrincipledMaterial { baseColor: "#5a646e"; metalness: 0.5; roughness: 0.4 }
            }
            Model {
                source: "#Cylinder"; scale: Qt.vector3d(0.55, 0.18, 0.55); position: Qt.vector3d(0, 9, 0)
                materials: PrincipledMaterial { baseColor: "#454f59"; metalness: 0.7; roughness: 0.3 }
            }
            Model {
                source: "#Cylinder"; scale: Qt.vector3d(0.62, 0.03, 0.62); position: Qt.vector3d(0, 2, 0)
                materials: PrincipledMaterial { baseColor: "#00b8ff"; emissiveFactor: Qt.vector3d(0.1, 0.5, 0.9) }
            }

            // designed parts attached here
            Repeater3D {
                model: root.partsFor("base")
                delegate: Model {
                    source: root.partSource(modelData)
                    scale: root.partScale(modelData)
                    position: root.partPos(modelData, index)
                    materials: PrincipledMaterial {
                        baseColor: modelData.color || "#9fb3c0"
                        roughness: 0.4
                        metalness: 0.25
                    }
                }
            }
            Node {
                id: yawNode
                eulerRotation.y: root.pose.base_yaw
                Model {
                    source: "#Cube"; scale: Qt.vector3d(0.3, 0.35, 0.3); position: Qt.vector3d(0, 26, 0)
                    materials: PrincipledMaterial { baseColor: "#e8eef2"; roughness: 0.3 }
                }
                Node {
                    id: shoulderNode
                    position: Qt.vector3d(0, root.px(60), 0)
                    eulerRotation.z: 90 - root.pose.shoulder
                    Model {
                        source: "#Sphere"; scale: Qt.vector3d(0.34, 0.34, 0.34)
                        materials: PrincipledMaterial { baseColor: "#d7dde3"; metalness: 0.8; roughness: 0.25 }
                    }
                    Model {
                        source: "#Cube"
                        scale: Qt.vector3d(0.2, root.px(root.robot.links ? root.robot.links[0] : 260) / 100, 0.2)
                        position: Qt.vector3d(0, root.px(root.robot.links ? root.robot.links[0] : 260) / 2, 0)
                        materials: PrincipledMaterial { baseColor: "#eef4f8"; roughness: 0.28 }
                    }
                    Model {
                        source: "#Cube"
                        scale: Qt.vector3d(0.21, root.px(root.robot.links ? root.robot.links[0] : 260) / 100 * 0.5, 0.21)
                        position: Qt.vector3d(0, root.px(root.robot.links ? root.robot.links[0] : 260) / 2, 0)
                        materials: PrincipledMaterial { baseColor: "#00b8cc"; roughness: 0.3 }
                    }

            // designed parts attached here
            Repeater3D {
                model: root.partsFor("link1")
                delegate: Model {
                    source: root.partSource(modelData)
                    scale: root.partScale(modelData)
                    position: root.partPos(modelData, index)
                    materials: PrincipledMaterial {
                        baseColor: modelData.color || "#9fb3c0"
                        roughness: 0.4
                        metalness: 0.25
                    }
                }
            }
                    Node {
                        id: elbowNode
                        position: Qt.vector3d(0, root.px(root.robot.links ? root.robot.links[0] : 260), 0)
                        eulerRotation.z: -root.pose.elbow
                        Model {
                            source: "#Sphere"; scale: Qt.vector3d(0.28, 0.28, 0.28)
                            materials: PrincipledMaterial { baseColor: "#2f9bff"; metalness: 0.4; roughness: 0.25; emissiveFactor: Qt.vector3d(0.02, 0.15, 0.4) }
                        }
                        Model {
                            source: "#Cube"
                            scale: Qt.vector3d(0.17, root.px(root.robot.links ? root.robot.links[1] : 240) / 100, 0.17)
                            position: Qt.vector3d(0, root.px(root.robot.links ? root.robot.links[1] : 240) / 2, 0)
                            materials: PrincipledMaterial { baseColor: "#eef4f8"; roughness: 0.28 }
                        }

            // designed parts attached here
            Repeater3D {
                model: root.partsFor("link2")
                delegate: Model {
                    source: root.partSource(modelData)
                    scale: root.partScale(modelData)
                    position: root.partPos(modelData, index)
                    materials: PrincipledMaterial {
                        baseColor: modelData.color || "#9fb3c0"
                        roughness: 0.4
                        metalness: 0.25
                    }
                }
            }
                        Node {
                            id: wristNode
                            position: Qt.vector3d(0, root.px(root.robot.links ? root.robot.links[1] : 240), 0)
                            eulerRotation.z: -root.pose.wrist
                            Model {
                                source: "#Sphere"; scale: Qt.vector3d(0.22, 0.22, 0.22)
                                materials: PrincipledMaterial { baseColor: "#d7dde3"; metalness: 0.8 }
                            }
                            Model {
                                source: "#Cube"
                                scale: Qt.vector3d(0.13, root.px(root.robot.links ? root.robot.links[2] : 130) / 100, 0.13)
                                position: Qt.vector3d(0, root.px(root.robot.links ? root.robot.links[2] : 130) / 2, 0)
                                materials: PrincipledMaterial { baseColor: "#8a929a"; metalness: 0.6; roughness: 0.3 }
                            }

            // designed parts attached here
            Repeater3D {
                model: root.partsFor("link3")
                delegate: Model {
                    source: root.partSource(modelData)
                    scale: root.partScale(modelData)
                    position: root.partPos(modelData, index)
                    materials: PrincipledMaterial {
                        baseColor: modelData.color || "#9fb3c0"
                        roughness: 0.4
                        metalness: 0.25
                    }
                }
            }
                            Node {
                                id: toolNode
                                position: Qt.vector3d(0, root.px(root.robot.links ? root.robot.links[2] : 130), 0)
                                // gripper fingers
                                Model {
                                    source: "#Cube"; scale: Qt.vector3d(0.05, 0.32, 0.05)
                                    position: Qt.vector3d(-(4 + (1 - root.pose.gripper) * 7), 13, 0)
                                    materials: PrincipledMaterial { baseColor: "#d94d33"; roughness: 0.35 }
                                }
                                Model {
                                    source: "#Cube"; scale: Qt.vector3d(0.05, 0.32, 0.05)
                                    position: Qt.vector3d(4 + (1 - root.pose.gripper) * 7, 13, 0)
                                    materials: PrincipledMaterial { baseColor: "#d94d33"; roughness: 0.35 }
                                }
                                // held hand tool (hoe, shovel, rake...): handle
                                // along the tool axis + blade at the end, shown
                                // while taskfx reports a generic tool in hand
                                Node {
                                    visible: root.pose.gripper > 0.4 && root.heldToolObj() !== null
                                    Model {
                                        source: "#Cylinder"; scale: Qt.vector3d(0.07, 0.24, 0.07); position: Qt.vector3d(0, 17, 0)
                                        materials: PrincipledMaterial { baseColor: "#8a5a2b"; roughness: 0.8 }
                                    }
                                    Model {
                                        source: "#Cube"; scale: Qt.vector3d(0.3, 0.05, 0.2); position: Qt.vector3d(0, 27, 0); eulerRotation.x: 25
                                        materials: PrincipledMaterial { baseColor: "#6e7a82"; metalness: 0.6; roughness: 0.35 }
                                    }
                                }
                                // held sponge
                                Model {
                                    visible: root.pose.gripper > 0.4 && root.robot.effectorType === "sponge_gripper"
                                    source: "#Cube"; scale: Qt.vector3d(0.22, 0.1, 0.16); position: Qt.vector3d(0, 16, 0)
                                    materials: PrincipledMaterial { baseColor: "#e8c832"; roughness: 0.9 }
                                }
                                // soap foam cap on the held sponge
                                Model {
                                    property var sp: {
                                        var objs = root.robot.objects || []
                                        for (var i = 0; i < objs.length; i++)
                                            if (objs[i].kind === "sponge") return root.st(objs[i])
                                        return {foam: 0}
                                    }
                                    visible: root.pose.gripper > 0.4 && sp.foam > 0.04
                                    source: "#Cube"
                                    scale: Qt.vector3d(0.23, 0.02 + 0.05 * sp.foam, 0.17)
                                    position: Qt.vector3d(0, 21.5, 0)
                                    materials: PrincipledMaterial { baseColor: "#f4fbff"; roughness: 0.9; opacity: 0.9 }
                                }
                                // held plate
                                Model {
                                    visible: root.pose.gripper > 0.4 && root.robot.effectorType === "plate_gripper"
                                    source: "#Cylinder"; scale: Qt.vector3d(0.5, 0.04, 0.5); position: Qt.vector3d(0, 20, 0)
                                    materials: PrincipledMaterial { baseColor: "#eef4f8"; roughness: 0.25 }
                                }
                                // held cup (pouring)
                                Model {
                                    visible: root.pose.gripper > 0.4 && (root.robot.effectorType === "pour_spout" || root.robot.effectorType === "two_finger")
                                    source: "#Cylinder"; scale: Qt.vector3d(0.2, 0.24, 0.2); position: Qt.vector3d(0, 18, 0)
                                    materials: PrincipledMaterial { baseColor: "#cfe3ea"; roughness: 0.3 }
                                }

            // designed parts attached here
            Repeater3D {
                model: root.partsFor("effector")
                delegate: Model {
                    source: root.partSource(modelData)
                    scale: root.partScale(modelData)
                    position: root.partPos(modelData, index)
                    materials: PrincipledMaterial {
                        baseColor: modelData.color || "#9fb3c0"
                        roughness: 0.4
                        metalness: 0.25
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

    MouseArea {
        anchors.fill: parent
        property real lastX: 0
        property real lastY: 0
        onPressed: (m) => { lastX = m.x; lastY = m.y }
        onPositionChanged: (m) => {
            if (pressed) {
                cam.yaw += (m.x - lastX) * 0.35
                cam.pitch = Math.max(-70, Math.min(10, cam.pitch + (m.y - lastY) * 0.25))
                lastX = m.x; lastY = m.y
            }
        }
        onWheel: (w) => { cam.dist = Math.max(200, Math.min(800, cam.dist - w.angleDelta.y * 0.4)) }
    }
    Text {
        visible: root.showHint
        anchors.bottom: parent.bottom; anchors.left: parent.left; anchors.margins: 10
        text: "Drag to orbit · scroll to zoom"
        color: T.mut; font.pixelSize: 11
    }
}
