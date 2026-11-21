"""Native Mitsuba rays for the same calibrated camera used by reconstruction."""
from __future__ import annotations

import copy
import numpy as np

_TYPES = {}


def calibrated_sensor(camera, settings, mi, dr):
    from .reconstruction import camera_model
    model = camera_model(camera, settings['width'], settings['height'])
    key = mi.variant()
    if key not in _TYPES:
        class CalibratedSensor(mi.Sensor):
            def __init__(self, model, camera, settings):
                props = mi.Properties()
                props['film'] = mi.load_dict({'type': 'hdrfilm', 'width': settings['width'], 'height': settings['height'],
                    'pixel_format': 'rgba' if settings.get('transparent_background') else 'rgb', 'component_format': 'float32', 'rfilter': {'type': 'box'}})
                props['sampler'] = mi.load_dict({'type': 'independent', 'sample_count': min(8, settings['spp'])})
                super().__init__(props)
                self.calibration = copy.deepcopy(model)
                self.output_size = (settings['width'], settings['height'])
                self.transform = mi.AffineTransform4f(np.linalg.inv(np.asarray(model['world_to_camera'])))
                self.near = float(model.get('near_m', camera.get('near_clip', .000001)))
                self.far = float(camera.get('far_clip', 10000))
                self.aperture = float(camera.get('aperture_radius', 0))
                self.focus = float(camera.get('focus_distance', 10))
                if self.near < 0 or self.far <= self.near or self.aperture < 0 or self.focus <= 0:
                    raise ValueError('Invalid calibrated camera clipping or lens dimensions')
                if model['projection'] == 'orthographic' and self.aperture:
                    raise ValueError('Orthographic calibrated camera cannot use a thin-lens aperture')
                self.m_needs_sample_3 = self.aperture > 0
                dr.make_opaque(self.transform)

            def _ray(self, time, sample2, sample3):
                c = self.calibration
                # Image observations locate a pixel centre at integer (x,y).
                px = sample2.x*c['width']-.5
                py = sample2.y*c['height']-.5
                tx, ty = (px-c['cx'])/c['fx'], (py-c['cy'])/c['fy']
                x, y = tx, ty
                k1, k2, p1, p2, k3 = c['distortion_coefficients']
                for _ in range(12):
                    r2 = x*x+y*y
                    radial = 1+k1*r2+k2*r2*r2+k3*r2*r2*r2
                    safe = dr.select(dr.abs(radial) > 0.00000001, radial, 0.00000001)
                    x, y = ((tx-2*p1*x*y-p2*(r2+2*x*x))/safe,
                            (ty-p1*(r2+2*y*y)-2*p2*x*y)/safe)
                if c['projection'] == 'orthographic':
                    local_o = mi.Point3f(x, y, self.near)
                    local_d = mi.Vector3f(0, 0, 1)
                elif self.aperture:
                    lens = mi.warp.square_to_uniform_disk_concentric(sample3)*self.aperture
                    local_o = mi.Point3f(lens.x, lens.y, 0)
                    local_d = dr.normalize(mi.Point3f(x*self.focus, y*self.focus, self.focus)-local_o)
                    local_o += local_d*self.near
                else:
                    local_d = dr.normalize(mi.Vector3f(x, y, 1))
                    local_o = mi.Point3f(local_d*self.near)
                ray = mi.Ray3f()
                ray.o = self.transform @ local_o
                ray.d = self.transform @ local_d
                ray.time = time
                ray.maxt = self.far-self.near
                return ray

            def sample_ray(self, time, sample1, sample2, sample3, active=True):
                return self._ray(time, sample2, sample3), mi.Spectrum(1)

            def sample_ray_differential(self, time, sample1, sample2, sample3, active=True):
                ray = mi.RayDifferential3f(self._ray(time, sample2, sample3))
                dx = self._ray(time, sample2+mi.Vector2f(1/self.output_size[0], 0), sample3)
                dy = self._ray(time, sample2+mi.Vector2f(0, 1/self.output_size[1]), sample3)
                ray.o_x, ray.o_y, ray.d_x, ray.d_y = dx.o, dy.o, dx.d, dy.d
                ray.has_differentials = True
                return ray, mi.Spectrum(1)

            def bbox(self):
                return mi.ScalarBoundingBox3f()

            def to_string(self):
                return 'Imaginery calibrated ' + self.calibration['projection'] + ' sensor'

        _TYPES[key] = CalibratedSensor
    return _TYPES[key](model, camera, settings)
