# NeoX pose effects and Blender handoff

In **Main Character Creator → Export → Pose effects (source JSON)…**, select an animation and save its effect data. The exporter reads Type 2 triggers from the character rig, their times from the animation annotations, and the named socket's bone and local transform. A cue keeps its Start, ForceStart or Stop event and the animation-stop flag. The matrix is column-major and maps NeoX effect coordinates into the glTF bone's local space. For sockets with an authored bind type, bit 2 indicates that rotation follows the socket.

The source JSON contains typed `.sfx` node trees, nested effect paths, sampled `.trk` data, and a list of material, texture, atlas, and model references. Load those assets from the local install when constructing the effect. The source JSON does not contain evaluated particles or include the game files themselves. The sample is scoped to character-rig cues. Outfit, wand and scene effects can be supplied by a caller that reads those separate definitions.

## Previewing a cue

Bind the effect to the named bone and apply the socket matrix. Advance the character animation and update its pose before stepping the effect. Spawn when the animation clock crosses the cue. After a seek, reset the running effects and replay the clock in short steps so an emitter or trail can rebuild its history. Start with a single sprite or trail to confirm attachment space, timing, UVs and opacity before adding nested emitters or custom shaders.

For a local check, the male action `bqb_sz_yylm` has two starts on `attack_point` at about 0.881 s, a start on `fx_root` at 3.018 s and a stop on `attack_point` at 4.019 s. Keeping the stop event in the timeline helps catch an effect that looks right on its first frame and stays active too long.

## Sending a sampled preview to Blender

The [Three.js capture reference](capture.mjs) consumes **already evaluated** meshes from an effect renderer. Pass a callback that identifies the meshes belonging to the action and returns each NeoX node type. For the instanced particle path the reference uses the runtime's `iPos`, `iAxisW`, `iAxisH`, `iRect` and `iColor` attributes. A different renderer can expand its own particles and supply the same output fields.

```js
const capture = new FxGeometryCapture(THREE, mesh => mesh.userData.effectType);
const frames = [];
for (let i = 0; i < frameCount; i++) {
  // Advance the actor and the effect renderer to the next sample first.
  frames.push(capture.frame(scene));
}
const bundle = {
  version: 1, name: actionName, fps: 30, frames,
  materials: capture.materials, textures: capture.textures,
  unsupported: [...capture.unsupported],
};
```

Write that object as `action.neox-fx.json`. Each frame contains the mesh parts for that time with world-space positions, triangle indices, UVs and RGBA vertex colors. Textures are base64-encoded PNGs. The optional `view` contains the camera's column-major world matrix, vertical FOV in degrees and aspect ratio. Optional `clips` entries give each segment's name and number of samples, and `cues` can supply the original trigger times for Blender timeline markers.

Install [blender_neox_fx.py](../blender_neox_fx.py) as a legacy add-on in Blender 4.5 or run it in background mode.

```sh
blender --background --python-exit-code 1 --python tools/blender_neox_fx.py -- action.neox-fx.json action.blend
```

The importer packs textures and creates editable frame meshes. The material nodes approximate alpha and emission. Camera-facing geometry is baked for the reference view, and NeoX-specific shaders and screen-space passes still need a Blender implementation. The editor's **source JSON** is intended for the preview renderer. The add-on consumes the renderer's **sampled JSON** after the geometry step.
