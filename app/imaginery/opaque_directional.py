"""Directional-light scene bounds stored as opaque native JIT data.

Mitsuba 3.9.1's directional emitter keeps a scalar scene bounding sphere.
Its center is therefore embedded in recorded transport kernels. Animated
geometry can change that center while leaving the light unchanged.

This app-local emitter delegates the light's properties and spectrum to the
pinned native directional plugin. Only the two methods that use the bounding
sphere are evaluated with opaque copies of the exact native sphere values.
The formulae follow src/emitters/directional.cpp at Mitsuba v3.9.1, Git blob
e9a2d8a7eaa57a9bd5b07b1a0c9562bfc4a74d4e (BSD-3-Clause, Mitsuba authors).

Call bind_directional_emitters(scene) after constructing the final scene.
Mitsuba's Python Emitter trampoline does not override C++ set_scene(), so the
scene constructor cannot invoke a Python implementation of that callback.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

VERSION = 1
IMPLEMENTATION_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
SOURCE = "https://github.com/mitsuba-renderer/mitsuba3/blob/v3.9.1/src/emitters/directional.cpp"
_CLASSES = {}


def _emitter_class():
    import mitsuba as mi
    import drjit as dr
    variant = mi.variant()
    if mi.__version__ != "3.9.1":
        raise RuntimeError("Opaque directional adapter requires its verified Mitsuba 3.9.1 contract")
    if variant not in {"llvm_ad_rgb", "cuda_ad_rgb"}:
        raise RuntimeError("Opaque directional adapter supports the studio's LLVM/CUDA RGB variants")
    if variant in _CLASSES:
        return _CLASSES[variant]

    class OpaqueDirectionalEmitter(mi.Emitter):
        def __init__(self, native):
            # Preserve both native transform matrices, rather than recomputing
            # an inverse or normalizing the authored direction a second time.
            transform = native.world_transform()
            props = mi.Properties("imaginery_opaque_directional")
            props.set_id(native.id())
            props["sampling_weight"] = native.sampling_weight()
            props["to_world"] = mi.ScalarAffineTransform4f(
                dr.slice(transform.matrix), dr.slice(transform.inverse_transpose))
            if native.get_medium() is not None:
                props["medium"] = native.get_medium()
            super().__init__(props)
            self.native = native
            self.m_flags = native.flags()
            self.m_needs_sample_2 = native.needs_sample_2()
            self.m_needs_sample_3 = native.needs_sample_3()
            self.bound_center = dr.opaque(mi.Point3f, [0.0, 0.0, 0.0])
            self.bound_radius = dr.opaque(mi.Float, 1.0)
            self.bound_record = {"bound": "native default unit sphere", "center": [0.0, 0.0, 0.0], "radius": 1.0}

        def bind_scene(self, scene):
            # Ask the native plugin itself to perform set_scene, including its
            # float rounding, epsilon inflation and empty-scene behavior.
            # Keep this probe temporary: a live scalar-bound native emitter in
            # the registry would itself reintroduce pose-specific vcall code.
            probe = mi.load_dict({"type": "directional"})
            probe.set_scene(scene)
            box = scene.bbox()
            center = box.bounding_sphere().center if box.valid() else mi.ScalarPoint3f(0.0)
            interaction = dr.zeros(mi.Interaction3f)
            interaction.p = mi.Point3f(center)
            sampled, weight = probe.sample_direction(interaction, mi.Point2f(0.5))
            radius = float(sampled.dist[0]) * 0.5
            self.bound_center = dr.opaque(mi.Point3f, [float(v) for v in center])
            self.bound_radius = dr.opaque(mi.Float, radius)
            self.bound_record = {"bound": "exact native directional.set_scene result",
                                 "center": [float(v) for v in center], "radius": radius,
                                 "bbox_valid": bool(box.valid())}
            del sampled, weight, probe

        def set_scene(self, scene):
            # Explicit Python callers get the same binding operation. The
            # C++ scene constructor does not dispatch this Python method.
            self.bind_scene(scene)

        def sample_direction(self, interaction, sample, active=True):
            result, weight = self.native.sample_direction(interaction, sample, active)
            radius = dr.maximum(self.bound_radius, dr.norm(interaction.p - self.bound_center))
            distance = 2.0 * radius
            result.p = interaction.p - result.n * distance
            result.dist = distance
            result.emitter = mi.EmitterPtr(self)
            return result, weight

        def sample_ray(self, time, sample1, sample2, sample3, active=True):
            offset = mi.warp.square_to_uniform_disk_concentric(sample2)
            transform = self.native.world_transform()
            direction = transform @ mi.Vector3f(0.0, 0.0, 1.0)
            perpendicular = transform @ mi.Vector3f(offset.x, offset.y, 0.0)
            origin = self.bound_center + (perpendicular - direction) * self.bound_radius
            interaction = dr.zeros(mi.SurfaceInteraction3f)
            interaction.t = 0.0
            interaction.time = time
            interaction.p = origin
            interaction.uv = sample2
            wavelengths, weight = self.native.sample_wavelengths(interaction, sample1, active)
            weight = weight * dr.pi * dr.square(self.bound_radius)
            return mi.Ray3f(origin, direction, time, wavelengths), mi.depolarizer(weight)

        def eval(self, interaction, active=True):
            return self.native.eval(interaction, active)

        def eval_direction(self, interaction, sample, active=True):
            return self.native.eval_direction(interaction, sample, active)

        def pdf_direction(self, interaction, sample, active=True):
            return self.native.pdf_direction(interaction, sample, active)

        def sample_wavelengths(self, interaction, sample, active=True):
            return self.native.sample_wavelengths(interaction, sample, active)

        def sample_position(self, time, sample, active=True):
            return self.native.sample_position(time, sample, active)

        def pdf_position(self, sample, active=True):
            return self.native.pdf_position(sample, active)

        def pdf_wavelengths(self, wavelengths, active=True):
            # The pinned native endpoint does not implement this operation.
            raise RuntimeError("[Endpoint] pdf_wavelengths(): not implemented")

        def bbox(self):
            return self.native.bbox()

        def world_transform(self):
            return self.native.world_transform()

        def traverse(self, callback):
            # A child node keeps native parameter ownership intact. Authored
            # studio light changes rebuild this immutable scene adapter.
            callback.put_object("native", self.native, mi.ParamFlags.Differentiable)
            callback.put("bound_center", self.bound_center, mi.ParamFlags.NonDifferentiable)
            callback.put("bound_radius", self.bound_radius, mi.ParamFlags.NonDifferentiable)

        def to_string(self):
            return "ImagineryOpaqueDirectional[" + str(self.bound_record) + "]"

    _CLASSES[variant] = OpaqueDirectionalEmitter
    return OpaqueDirectionalEmitter


def make_directional_emitter(description):
    """Construct the unchanged native light plus an opaque-bound adapter."""
    import mitsuba as mi
    if description.get("type") != "directional":
        raise ValueError("Expected a native directional emitter description")
    emitter_class = _emitter_class()
    native = mi.load_dict(description)
    return emitter_class(native)


def bind_directional_emitters(scene):
    """Bind completed scene bounds and return JSON audit data for each light."""
    emitter_class = _emitter_class()
    records = []
    for emitter in scene.emitters():
        if isinstance(emitter, emitter_class):
            emitter.bind_scene(scene)
            records.append({"native_id": emitter.id(), "version": VERSION,
                            "implementation_sha256": IMPLEMENTATION_SHA256,
                            "source": SOURCE, "storage": "opaque native float32",
                            **emitter.bound_record})
    return records
