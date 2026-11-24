#!/usr/bin/env node
'use strict';

// Read-only consumer of an explicitly retained, static GLB. The authoritative
// scene, editable mesh, UV charts and paint stay in Imaginery's ProjectStore.
// This worker writes only derived observation artifacts in output_dir.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {performance} = require('node:perf_hooks');

const SCHEMA = 'imaginery.ink-observation-worker.v051';
const ROOT = path.resolve(__dirname, '../..');
const INK_ROOT = path.join(ROOT, 'vendor', 'ink');
const PIN = '14f79c2d062b101fe5f8f69db46ae7f71b801d4a';
const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
const fileHash = file => hash(fs.readFileSync(file));
const jsonBytes = value => Buffer.from(JSON.stringify(value, null, 2) + '\n');

function object(value, name, allowed) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw Error(name + ' must be an object');
  if (Object.keys(value).some(key => !allowed.includes(key))) throw Error(name + ' contains an unsupported field');
  return value;
}
function number(value, fallback, name, low, high, integer = false) {
  const v = value === undefined ? fallback : value;
  if (typeof v !== 'number' || !Number.isFinite(v) || v < low || v > high || integer && !Number.isSafeInteger(v))
    throw Error(name + ' is outside its finite admitted range');
  return v;
}
function settings(raw = {}) {
  object(raw, 'settings', ['width', 'height', 'spacing_m', 'max_splats', 'seed',
    'yaw_degrees', 'pitch_degrees', 'light_direction', 'ambient']);
  const light = raw.light_direction ?? [-.5, .8, .7];
  if (!Array.isArray(light) || light.length !== 3 ||
      light.some(n => typeof n !== 'number' || !Number.isFinite(n) || Math.abs(n) > 1000000) ||
      Math.hypot(...light) < .000001) throw Error('light_direction must be a finite nonzero Y-up vector');
  return {
    width: number(raw.width, 512, 'width', 32, 1024, true),
    height: number(raw.height, 512, 'height', 32, 1024, true),
    spacing_m: number(raw.spacing_m, .015, 'spacing_m', .0001, 10),
    max_splats: number(raw.max_splats, 100000, 'max_splats', 1, 250000, true),
    seed: number(raw.seed, 7, 'seed', 0, 4294967295, true),
    yaw_degrees: number(raw.yaw_degrees, 30, 'yaw_degrees', -360, 360),
    pitch_degrees: number(raw.pitch_degrees, 18, 'pitch_degrees', -85, 85),
    light_direction: light.slice(),
    ambient: number(raw.ambient, .36, 'ambient', 0, 1)
  };
}
function bounds(points) {
  if (!points.length || points.length % 3) throw Error('A bounded nonempty source mesh is required');
  const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < points.length; i++) {
    if (!Number.isFinite(points[i])) throw Error('Source mesh contains nonfinite coordinates');
    const axis = i % 3;
    lo[axis] = Math.min(lo[axis], points[i]); hi[axis] = Math.max(hi[axis], points[i]);
  }
  return {min: lo, max: hi};
}
function fitTranslation(box) {
  return [-(box.min[0] + box.max[0]) / 2, -box.min[1], -(box.min[2] + box.max[2]) / 2];
}
function glbDocument(bytes) {
  if (bytes.length < 20 || bytes.length > 1048576 || bytes.readUInt32LE(0) !== 0x46546c67 ||
      bytes.readUInt32LE(4) !== 2 || bytes.readUInt32LE(8) !== bytes.length)
    throw Error('Observation requires a complete GLB 2.0 file of at most 1 MB');
  let document, binary;
  for (let offset = 12; offset < bytes.length;) {
    if (offset + 8 > bytes.length) throw Error('Incomplete GLB chunk');
    const length = bytes.readUInt32LE(offset), type = bytes.readUInt32LE(offset + 4);
    const begin = offset + 8, end = begin + length;
    if (length % 4 || end > bytes.length) throw Error('Invalid GLB chunk length');
    if (type === 0x4e4f534a && offset === 12 && document === undefined)
      document = JSON.parse(bytes.toString('utf8', begin, end));
    else if (type === 0x004e4942 && binary === undefined) binary = bytes.subarray(begin, end);
    else throw Error('Observation accepts one JSON and one binary GLB chunk');
    offset = end;
  }
  if (!document || !binary) throw Error('GLB must retain JSON and binary chunks');
  if ((document.animations || []).length || (document.skins || []).length ||
      (document.meshes || []).some(mesh => (mesh.primitives || []).some(p => (p.targets || []).length)))
    throw Error('Ink observation requires an explicitly compiled static rigid GLB');
  return {document, binary};
}
function embeddedImage(item, document, binary) {
  if (typeof item.uri === 'string') {
    const match = /^data:(image\/png|image\/jpeg);base64,([A-Za-z0-9+/]*={0,2})$/.exec(item.uri);
    if (!match) throw Error('Observation image dependencies must be embedded');
    return {mime: match[1], bytes: Buffer.from(match[2], 'base64')};
  }
  const view = document.bufferViews?.[item.bufferView];
  if (!view || view.buffer !== 0 || !Number.isInteger(view.byteOffset ?? 0) ||
      !Number.isInteger(view.byteLength) || (view.byteOffset ?? 0) < 0 || view.byteLength < 1 ||
      (view.byteOffset ?? 0) + view.byteLength > binary.length) throw Error('Invalid embedded image buffer');
  return {mime: item.mimeType, bytes: binary.subarray(view.byteOffset ?? 0, (view.byteOffset ?? 0) + view.byteLength)};
}
function originalImages(document, binary) {
  return (document.images || []).map((item, index) => {
    const image = embeddedImage(item, document, binary);
    if (image.mime !== 'image/png' || image.bytes.length < 33 ||
        image.bytes.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a')
      throw Error('This pinned observation decoder requires embedded PNG images');
    return {index, name: item.name ?? null, mime_type: image.mime, bytes: image.bytes.length,
      sha256: hash(image.bytes), width: image.bytes.readUInt32BE(16), height: image.bytes.readUInt32BE(20)};
  });
}
function sampleIds(count, maximum = 16) {
  return [...new Set(Array.from({length: Math.min(maximum, count)}, (_, i) =>
    Math.round(i * (count - 1) / Math.max(1, Math.min(maximum, count) - 1))))];
}
function dependencies(ink) {
  const selected = new Set([__filename, process.execPath, path.join(INK_ROOT, 'package.json'),
    ...ink.files(), ...ink.demoFiles(), ...Object.keys(require.cache)]);
  return [...selected].map(file => fs.realpathSync(file)).sort().map(file => ({
    path: file, sha256: fileHash(file), bytes: fs.statSync(file).size
  }));
}
function materialSummary(document) {
  return (document.materials || []).map((material, index) => ({
    index, name: material.name ?? null,
    source_material_id: material.extras?.imaginery_material_id ?? null,
    base_color_factor: material.pbrMetallicRoughness?.baseColorFactor ?? [1, 1, 1, 1],
    roughness_factor: material.pbrMetallicRoughness?.roughnessFactor ?? 1,
    metallic_factor: material.pbrMetallicRoughness?.metallicFactor ?? 1,
    metallic_texture_present: material.pbrMetallicRoughness?.metallicRoughnessTexture !== undefined,
    alpha_mode: material.alphaMode ?? 'OPAQUE',
    unsupported_material_extensions: Object.keys(material.extensions || {}).filter(name =>
      name !== 'KHR_materials_emissive_strength'),
    occlusion_texture_ignored: material.occlusionTexture !== undefined,
    double_sided_source: material.doubleSided ?? false
  }));
}
function writeNew(folder, name, bytes) {
  const filename = path.join(folder, name);
  fs.writeFileSync(filename, bytes, {flag: 'wx'});
  return {path: name, sha256: hash(bytes), bytes: bytes.length};
}

async function execute(request) {
  const started = performance.now();
  object(request, 'request', ['input_glb', 'output_dir', 'settings']);
  if (typeof request.input_glb !== 'string' || !path.isAbsolute(request.input_glb) ||
      typeof request.output_dir !== 'string' || !path.isAbsolute(request.output_dir))
    throw Error('input_glb and output_dir must be absolute paths');
  const chosen = settings(request.settings), input = fs.realpathSync(request.input_glb);
  const stat = fs.statSync(input);
  if (!stat.isFile() || stat.size > 1048576) throw Error('Input must be one regular GLB file of at most 1 MB');
  const bytes = fs.readFileSync(input), inputHash = hash(bytes);
  const {document, binary} = glbDocument(bytes);
  const sourceImages = originalImages(document, binary);
  const ink = require(INK_ROOT), png = require(path.join(INK_ROOT, 'cli', 'png.js'));
  // The host materializes this exact bundle before invoking the worker. Do not
  // accept a timestamp-only cache as proof of which Ink code will be executed.
  const bundle = path.join(INK_ROOT, 'dist', 'standalone.js');
  const expected = ink.bundle() + '\nconst SCENES = [];\n' + ink.demos() +
    '\nmodule.exports = { SCENES, ' + ink.EXPORTS + ' };\n';
  if (!fs.existsSync(bundle) || fs.readFileSync(bundle, 'utf8') !== expected)
    throw Error('Pinned Ink bundle must be materialized from exact source bytes before observation');
  const {KIT: K} = ink.load();
  const dependencyBefore = dependencies(ink);
  const decodeCalls = [];
  const asset = await ink.readAsset(input, {decodeImage(image, mime, limits) {
    if (mime !== 'image/png') throw Error('Ink observation requires embedded PNG textures');
    const data = Buffer.from(image), raster = png.raster(data);
    const rgba = raster.max === 255 ? raster.data : Uint8Array.from(raster.data, v => Math.round(v * 255 / raster.max));
    decodeCalls.push({source_sha256: hash(data), original_width: raster.w, original_height: raster.h,
      requested_max_edge: limits?.maxEdge ?? null});
    return {width: raster.w, height: raster.h, pixels: rgba};
  }});
  const original = ink.readMesh(input, {attributes: true});
  const imported = K.mesh.make(asset.positions, asset.triangles);
  const fitted = K.mesh.fit(imported, {});
  if (original.pos.length !== fitted.pos.length || original.tri.length !== fitted.tri.length ||
      original.tri.some((n, i) => n !== fitted.tri[i])) throw Error('Imported preview lost source triangle correspondence');
  const sourceBounds = bounds(original.pos), importedBounds = bounds(imported.pos), fittedBounds = bounds(fitted.pos);
  const translationA = fitTranslation(sourceBounds), translationB = fitTranslation(importedBounds);
  const totalTranslation = translationA.map((value, axis) => value + translationB[axis]);
  let maximumError = 0;
  for (let i = 0; i < fitted.pos.length; i += 3) maximumError = Math.max(maximumError,
    Math.hypot(...[0, 1, 2].map(axis => fitted.pos[i + axis] - original.pos[i + axis] - totalTranslation[axis])));
  const sampler = K.authoring.assetTextures.sampler(asset);
  const samples = sampleIds(asset.triangles.length / 3).map(face => {
    const ids = asset.triangles.slice(face * 3, face * 3 + 3);
    const vertices = ids.map(id => asset.positions.slice(id * 3, id * 3 + 3));
    const normal = K.V.norm(K.V.cross(K.V.sub(vertices[1], vertices[0]), K.V.sub(vertices[2], vertices[0])));
    return {face_index: face, vertex_indices: ids, barycentric: [1 / 3, 1 / 3, 1 / 3],
      position_m: [0, 1, 2].map(axis => vertices.reduce((sum, p) => sum + p[axis], 0) / 3),
      material: sampler.materialAt(face, 1 / 3, 1 / 3, normal)};
  });
  const world = K.authoring.assetSurfaces.world(asset, {
    geometry: 'mesh', res: chosen.spacing_m, maxSplats: chosen.max_splats, seed: chosen.seed,
    light: chosen.light_direction, ambient: chosen.ambient,
    cam: {yaw: chosen.yaw_degrees * Math.PI / 180, pitch: chosen.pitch_degrees * Math.PI / 180}
  });
  if (!Number.isSafeInteger(world.count) || world.count < 1 || world.count > chosen.max_splats)
    throw Error('Ink did not produce a bounded nonempty splat observation');
  if (world.mesh.verts !== fitted.pos.length / 3 || world.mesh.tris !== fitted.tri.length / 3)
    throw Error('Splat emitter mesh counts differ from the checked consumer');
  const frame = ink.render(world, {w: chosen.width, h: chosen.height, px: 1, raw: true, t: 0});
  if (frame.w !== chosen.width || frame.h !== chosen.height || frame.rgb.length !== frame.w * frame.h * 3)
    throw Error('Ink image dimensions differ from the observation request');
  if (fileHash(input) !== inputHash) throw Error('Retained input changed during Ink observation');
  const dependencyAfter = dependencies(ink), current = new Map(dependencyAfter.map(item => [item.path, item.sha256]));
  for (const item of dependencyBefore) if (current.get(item.path) !== item.sha256)
    throw Error('Ink implementation changed during observation: ' + item.path);
  const consumerImages = (asset.texture?.images || []).map((image, index) => {
    const decoded = decodeCalls[index];
    if (!decoded) throw Error('Imported texture lacks a recorded decoder input');
    return {index, ...decoded, width: image.width, height: image.height,
      rgb_sha256: hash(Buffer.from(image.rgb, 'base64')),
      alpha_sha256: image.alpha ? hash(Buffer.from(image.alpha, 'base64')) : null,
      resampled: image.width !== decoded.original_width || image.height !== decoded.original_height};
  });
  if (consumerImages.length !== decodeCalls.length) throw Error('Texture decoder count differs from retained consumer images');
  fs.mkdirSync(request.output_dir, {recursive: true});
  if (fs.lstatSync(request.output_dir).isSymbolicLink()) throw Error('Output directory must not be a symbolic link');
  const output = fs.realpathSync(request.output_dir);
  for (const name of ['preview.png', 'portable-asset.json', 'worker-receipt.json'])
    if (fs.existsSync(path.join(output, name))) throw Error('Observation output already exists: ' + name);
  const preview = writeNew(output, 'preview.png', png.encode(frame.w, frame.h, frame.rgb));
  const portable = writeNew(output, 'portable-asset.json', jsonBytes(asset));
  const receipt = {
    schema: SCHEMA, status: 'completed',
    input: {path: input, sha256: inputHash, bytes: bytes.length},
    output: {...preview, width: frame.w, height: frame.h}, portable_asset: portable, settings: chosen,
    geometry: {
      source: {vertices: original.pos.length / 3, triangles: original.tri.length / 3, bounds_m: sourceBounds},
      imported: {vertices: imported.pos.length / 3, triangles: imported.tri.length / 3, bounds_m: importedBounds},
      consumer: {vertices: fitted.pos.length / 3, triangles: fitted.tri.length / 3, bounds_m: fittedBounds},
      source_up_axis: 'Y', consumer_up_axis: 'Y', units: 'm', metric_scale: 1,
      triangle_indices_preserved: true, original_to_imported_translation_m: translationA,
      imported_to_splat_translation_m: translationB, total_translation_m: totalTranslation,
      maximum_position_error_after_translation_m: maximumError, rounding_step_m: .00001,
      samples: sampleIds(original.pos.length / 3, 8).map(index => ({vertex_index: index,
        source_m: Array.from(original.pos.slice(index * 3, index * 3 + 3)),
        consumer_m: Array.from(fitted.pos.slice(index * 3, index * 3 + 3))}))
    },
    textures: {source_images: sourceImages, consumer_images: consumerImages,
      source_materials: materialSummary(document), resampling_applied: consumerImages.some(item => item.resampled),
      resampling_method: 'Nearest source pixel at destination texel centers; no modification of the original GLB'},
    sampling: {splat_count: world.count, spacing_m: chosen.spacing_m, max_splats: chosen.max_splats,
      stored_floats_per_splat: 16, geometry_mode: 'mesh',
      float32_sha256: hash(Buffer.from(world.data.buffer, world.data.byteOffset, world.count * 16 * 4)),
      float32_byte_length: world.count * 16 * 4},
    camera: {...world.cam, coordinates: 'object-centered grounded Y-up metres', fov_degrees: 38},
    material_samples: samples,
    limitations: {
      source_changed: false, lossless_texture_import_claimed: false,
      source_image_dimensions_preserved: !consumerImages.some(item => item.resampled),
      measured_geometry_exact_after_translation: maximumError === 0, physically_based_material_equivalence: false,
      supported_channels: ['base_color', 'normal', 'roughness', 'emission', 'alpha'],
      metallic_response_supported: false, occlusion_map_supported: false,
      source_glb_retained: true, source_materials_and_uv_retained_in_glb: true,
      flat_face_color_levels: 16, imported_uv_rounding_step: .00001,
      imported_normal_component_quantization: 'signed values quantized to 1/127 steps in Uint8',
      surface_normal_policy: 'Authored vertex normals are used only with a normal-map binding; other surfaces use geometric face normals',
      maximum_input_glb_bytes: 1048576, maximum_vertices: 3072, maximum_triangles: 3072,
      maximum_imported_absolute_coordinate_m: 12, maximum_mesh_area_m2: 60,
      maximum_texture_edge: consumerImages.length > 1 ? 64 : 128, maximum_total_texels: 16384,
      rendering: 'Pinned Ink CPU Gaussian surface stamps with per-pixel UV shading; raw output skips final palette recoloring',
      lighting: 'Declared directional light and ambient with the pinned roughness highlight approximation; scene lights are not consumed'
    },
    implementation: {upstream_reference: PIN, worker: __filename, node: process.execPath,
      node_version: process.version, files: dependencyAfter, identity_sha256: hash(jsonBytes(dependencyAfter))},
    resources: {elapsed_seconds: (performance.now() - started) / 1000,
      max_rss_bytes: process.resourceUsage().maxRSS * 1024}
  };
  writeNew(output, 'worker-receipt.json', jsonBytes(receipt));
  return receipt;
}

if (require.main === module) {
  (async () => {
    try {
      const input = fs.readFileSync(0, 'utf8');
      if (Buffer.byteLength(input) > 16384) throw Error('Observation request exceeds 16 kB');
      process.stdout.write(JSON.stringify(await execute(JSON.parse(input))) + '\n');
    } catch (error) {
      process.stderr.write(JSON.stringify({schema: SCHEMA, status: 'failed', error: error.message}) + '\n');
      process.exitCode = 1;
    }
  })();
}
module.exports = {execute, settings};
