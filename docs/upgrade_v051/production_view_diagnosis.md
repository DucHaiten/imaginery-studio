# Required native views retain the authored source basis

workflow.observe captures required production views through ProjectWorkflow.ensure_observations. A view's camera and optional evaluation time are observation controls. They do not replace the project's authored camera, playhead or source checkpoint.

The actual vise_attempt_c exposed an integration defect at this boundary. Its final bottom view was available for a real image review, but diagnosis.create could not bind that view to the same owned AuthoringSession. The strict binding check reported that the diagnosis source differed from the retained authoring checkpoint. The render job had received a copied source whose camera was already changed to the view camera, despite also receiving a separate camera_override. For an explicit-time view, the copied source's timeline was likewise changed before capture.

The stored project had not changed. The incorrect object passed to the render manager caused requested_source.json and input_basis to describe the view-modified source instead of the authored checkpoint. This distinction matters because native diagnosis must retain both the exact image conditions and the exact source it is authorized to repair.

## Source and view controls

ensure_observations now submits the unmodified authored source to RenderManager.submit. It supplies the declared view camera only through camera_override. When a view explicitly includes a time, including time zero, it additionally supplies timeline_override with that time and evaluate true. Views without an explicit time keep the authored timeline controls.

The existing render manager first retains the authored source and its full input basis. It applies timeline_override to a private compilation copy and applies camera_override to the compiled observation. The job, compiled snapshot, frame and cache identity retain the actual requested view conditions. This is the same source-versus-observation separation already used by AuthoringSession.observe.

The diagnosis source equality and authoring checkpoint checks are unchanged. diagnosis.create still requires its retained job input basis to equal both the current source basis and the exact owned checkpoint. It also binds the actual camera, time, evaluation mode, raster settings and presented image hash. A camera or time mismatch is not ignored to make a repair pass.

## Regression scope and retained attempts

The native tests in tests/test_diagnosis_repair_v051.py capture a required view through the public workflow.observe operation with a camera different from the authored camera. They verify exact requested source bytes and checkpoint basis, create a diagnosis bound to the real image, perform a private native probe, reopen the ordinary service and apply the measured repair through the original authoring owner. The original camera, timeline, workflow goal and neighboring source remain unchanged. The changed subject material requires a new observation of the same original view; the old frame does not silently become current evidence.

Two explicit-time cases use times zero and one while the authored playhead remains at 0.25 seconds with evaluation disabled. The native snapshots and world-point measurements use the requested evaluated pose, while requested_source.json, input_basis and the current authored source preserve the original playhead, evaluation flag, camera and checkpoint. A repeated observation request reuses the correctly bound current frame.

The failed vise_attempt_c and its unresolved action remain historical evidence. They are not rebound to the new implementation, and the source-binding guard is not relaxed. A fresh vise attempt supplies current production qualification on the repaired basis. The interrupted final_validation_attempt_d is also retained with its actual process exit, partial log, exact source bytes and explicit interruption reason; it is not a completed regression result.
