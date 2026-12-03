// Renderer-side reference for sampling evaluated effect meshes into the bundle
// consumed by ../blender_neox_fx.py.
export const MAX_FX_FRAMES = 240;
const MAX_VERTICES = 1_000_000;
const positive = value => Math.max(0, value);
const rounded = values => values.map(value => Number(value.toFixed(6)));

function parts(mesh) {
  const geometry = mesh.geometry;
  const length = geometry.index?.count ?? geometry.getAttribute('position').count;
  const start = geometry.drawRange.start;
  const end = Math.min(length, start + geometry.drawRange.count);
  const groups = Array.isArray(mesh.material) ? geometry.groups : [{ start: 0, count: length, materialIndex: 0 }];
  return groups.map(group => ({
    material: Array.isArray(mesh.material) ? mesh.material[group.materialIndex] : mesh.material,
    first: Math.max(start, group.start), last: Math.min(end, group.start + group.count),
  })).filter(group => group.material?.visible && group.last - group.first >= 3);
}

function packMesh(mesh, first, last, material, baked, tintDefault) {
  const geom = mesh.geometry, index = geom.index, uv = geom.attributes.uv;
  const { iPos, iAxisW, iAxisH, iRect, iColor, fxColor, color } = geom.attributes;
  const uniforms = material.uniforms || {};
  const tint = uniforms.tint?.value || tintDefault, ratio = uniforms.mulRatio?.value ?? 1;
  const map = uniforms.map?.value || material.map;
  const xform = uniforms.uvXform?.value || tintDefault;
  const positions = [], uvs = [], colors = [], indices = [];
  const count = iPos ? geom.instanceCount : 1;
  mesh.skeleton?.update();
  for (let instance = 0; instance < count; instance++) {
    const vertices = new Map();
    for (let i = first; i < last - (last - first) % 3; i++) {
      const vertex = index ? index.getX(i) : i;
      if (!vertices.has(vertex)) {
        vertices.set(vertex, positions.length / 3);
        mesh.getVertexPosition(vertex, baked);
        if (iPos) {
          const x = baked.x * 2, y = baked.y * 2;
          baked.set(iPos.getX(instance) + x * iAxisW.getX(instance) + y * iAxisH.getX(instance),
            iPos.getY(instance) + x * iAxisW.getY(instance) + y * iAxisH.getY(instance),
            iPos.getZ(instance) + x * iAxisW.getZ(instance) + y * iAxisH.getZ(instance));
        }
        baked.applyMatrix4(mesh.matrixWorld);
        positions.push(baked.x, baked.y, baked.z);
        const u = uv?.getX(vertex) ?? 0, v = uv?.getY(vertex) ?? 0;
        const texU = iRect ? iRect.getX(instance) + u * iRect.getZ(instance) : u * xform.x + (uniforms.uvXform ? xform.z : 0);
        const texV = iRect ? iRect.getY(instance) + (1 - v) * iRect.getW(instance) : v * xform.y + (uniforms.uvXform ? xform.w : 0);
        uvs.push(texU, map && !map.flipY ? 1 - texV : texV);
        const attribute = iColor || fxColor || color;
        const k = iColor ? instance : vertex;
        colors.push(
          positive((attribute?.getX(k) ?? material.color?.r ?? 1) * tint.x * ratio),
          positive((attribute?.getY(k) ?? material.color?.g ?? 1) * tint.y * ratio),
          positive((attribute?.getZ(k) ?? material.color?.b ?? 1) * tint.z * ratio),
          positive((attribute?.itemSize === 4 ? attribute.getW(k) : 1) * tint.w * ratio * (material.opacity ?? 1)),
        );
      }
      indices.push(vertices.get(vertex));
    }
  }
  return { positions: rounded(positions), uv: rounded(uvs), color: rounded(colors), indices };
}

export class FxGeometryCapture {
  materials = [];
  textures = [];
  unsupported = new Set();
  #textureIds = new WeakMap();
  #materialIds = new Map();
  #vertices = 0;

  constructor(THREE, drawableType) {
    this.THREE = THREE;
    this.drawableType = drawableType;
    this.vertex = new THREE.Vector3();
    this.defaultTint = new THREE.Vector4(1, 1, 1, 1);
  }

  textureId(texture) {
    if (!texture?.image?.width) return null;
    if (this.#textureIds.has(texture)) return this.#textureIds.get(texture);
    let id = null;
    try {
      const canvas = document.createElement('canvas');
      const { width, height } = texture.image;
      const ratio = Math.min(1, 2048 / Math.max(width, height));
      canvas.width = Math.max(1, Math.round(width * ratio));
      canvas.height = Math.max(1, Math.round(height * ratio));
      canvas.getContext('2d').drawImage(texture.image, 0, 0, canvas.width, canvas.height);
      id = this.textures.push(canvas.toDataURL('image/png').split(',')[1]) - 1;
    } catch {
      this.unsupported.add('image could not be captured');
    }
    this.#textureIds.set(texture, id);
    return id;
  }

  frame(scene) {
    scene.updateMatrixWorld(true);
    const meshes = [];
    scene.traverseVisible(mesh => {
      if (!mesh.isMesh || !mesh.geometry?.attributes.position) return;
      const type = this.drawableType(mesh);
      if (!type) return;
      for (const { first, last, material } of parts(mesh)) {
        if (type === 'Model' && material.isShaderMaterial && !material.uniforms?.map) {
          this.unsupported.add('custom model shader');
        }
        if (material.uniforms?.useMask?.value) this.unsupported.add('separate mask texture');
        if (material.blending === this.THREE.CustomBlending) this.unsupported.add('custom blend equation');
        const geometry = packMesh(mesh, first, last, material, this.vertex, this.defaultTint);
        if (!geometry.indices.length) continue;
        this.#vertices += geometry.positions.length / 3;
        if (this.#vertices > MAX_VERTICES) throw new Error('特效超过单次导出的几何上限');
        const texture = this.textureId(material.uniforms?.map?.value || material.map);
        const additive = material.blending === this.THREE.AdditiveBlending;
        const key = JSON.stringify([texture, additive]);
        if (!this.#materialIds.has(key)) this.#materialIds.set(key, this.materials.push({ texture, additive }) - 1);
        meshes.push({ type, material: this.#materialIds.get(key), ...geometry });
      }
    });
    return meshes;
  }
}
