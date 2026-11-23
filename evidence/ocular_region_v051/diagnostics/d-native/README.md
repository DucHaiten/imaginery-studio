# Attempt D native diagnostic: closed lid backfaces

The two PNG files are unchanged native Mitsuba CPU outputs at 480 by 480 pixels, 24 samples per pixel, two threads and maximum path depth five. The open image is at 0 seconds, revision 52; the closed image is at 0.5161795918367347 seconds, revision 54. Both jobs completed on application identity bd27bc2bb9d84e92aa5a9532001a5fb97a515e718ee5a75aa597176b0a60f01c. These are diagnostic frames from before the later carrier and lid-material corrections.

The closed image has black areas over the lids. The retained picks show that sampled pixels (122, 222), (127, 214), (301, 222) and (302, 214) each have PNG RGB values [0, 0, 0] and hit a real upper or lower lid primitive. These pixels are occupied by lid geometry. The geometric normal points away from the camera in each case; its dot product with the direction toward the camera is respectively about -0.966, -0.751, -0.866 and -0.613.

All four picked surfaces used the single-sided principled skin-grid material. Its retained source has no two-sided flag, and the native material audit has no two-sided adapter. The black closed pixels therefore identify unshaded lid backfaces. closed-picks.json is the original pick output. backface-diagnosis.json separately records the pixel measurements, facing calculation, source material, native material audit and exact picked-mesh identities.

The correction creates a per-actor clone named face-actor-ocular-lid-skin, retains the source skin inputs and enables native.two_sided on that clone. Only the new upper and lower lid parts use it. Existing material entries and global material behavior are unchanged. The isolated clone and unchanged original materials are covered by the separate 30-case carrier regression package. Corrected native images belong to a later attempt; the original D images here remain unchanged.

The open and closed subdirectories retain the original job, settings and frame receipts. native-observations.json records time, camera, renderer, source identities and identities of larger snapshot, EXR and closure files. Full project histories and those large payloads are not duplicated here. This package records the diagnosed native symptom and its input basis, without claiming final appearance or character acceptance.

This directory has its own manifest. The pre-existing diagnostics/manifest.json remains unchanged and continues to describe only its earlier A/B/C package.
