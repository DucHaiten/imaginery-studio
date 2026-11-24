# Progress.20 final metadata reconciliation

The generator is prepared outside the repository. It has not been run against
the real manifest and has not modified the repository or publication staging.
Only syntax and the names of the 30 original exits were inspected during
preparation. No application tests, native renders or prepare operations run here.

## Inputs

Start from manifest.example.json, replace every explicit future-input
placeholder, and add all source, helper, regression, compact consumer, actual
review and directly published image mappings required by the owner. Each
direct_inputs entry has source, path, sha256 and bytes. source is an existing
local file; path is its exact repository destination. New evidence destinations
must be under evidence/progress20/. Existing source inputs outside that prefix
are checked against their current repository bytes and are never overwritten.

Proof numeric_path and review_paths values may be either a mapped repository
path or an absolute source path. An absolute source must have exactly one
mapping in direct_inputs. The six task IDs and their original exit names are
fixed in the generator and compared with the inherited control record before
any output is written:

- P1-QUALIFY-01 reads the original nine names from checks and requires all
  additional original P1 checks plus full_P1_complete to be true. Its separate
  actual review files must identify at least two distinct reviewers.
- INK-SOURCE-01 reads two results and requires a separate actual image review.
- P2-CLOTH-SURFACE-01 reads four results, not checks. Its actual review must
  contain cloth_multiview_review_complete=true. The numeric summary's own
  final_visual_review_supplied=false is preserved in its original bytes.
- P2-CLOTH-NORMAL-01 reads five results and requires a passed actual review.
- RENDER-CPU-REPLAY-01 reads five results and uses application_sha256 for its
  current implementation identity.
- P2-PORTRAIT-SURFACE-01 reads five results and requires the actual final
  portrait review supplied after the final consumer work.

All other numeric sources use implementation_hash. Every original named value
must be the JSON boolean true, not a truthy number or string. A source containing
passed=false is rejected. Current sources must bind the exact frozen
26fd6eba898fe3e3cfae3a16ffba465e9a57e120d50c0d3e77b36bfdce9ca57c application.

code_basis has the same file mapping shape and must publish at
evidence/progress20/final-code-basis.json. The generator authenticates every
implementation_files entry against the isolated repo and binds each file as a
direct wrapper/control input, as well as the manifest itself. It checks both
the ordered manifest digest and the unchanged application's implementation_hash
function. Root does not need to duplicate these entries in direct_inputs.

## Archive bindings

archive.index and archive.verification are authenticated file mappings.
parts_source_directory locates the already sealed part files.
parts_repository_directory is the repository directory containing both those
parts and index.json. The generator reads the original multipart index, derives
every part mapping, and authenticates its bytes against that index. The index
must have schema imaginery.multipart-zip.v1 and the original ordered
part-00001.bin naming scheme.

The verification receipt must record verified=true or passed=true, an index
object whose sha256 is the exact mapped index hash, all_part_bytes_verified=true
and all_payload_bytes_verified=true. If it records manifest_sha256, that value
must equal the sealed index's manifest identity. These fields must describe an
actual completed full archive verification. The generator does not substitute
these booleans for running the archive verifier.

Keep the verification receipt outside the multipart directory: the strict
reader permits only index.json and its declared part files in that directory.
Pack and restore helper sources should be mapped under evidence/progress20/tools/.

## Pending hair task

next_task.selection_review_path must identify one of the actual final portrait
reviews. next_task.selection_observation must be an exact string value appearing
in that review. The reason is derived from the bound review and reused verbatim
in control and execution_index. The selected task is P2-PORTRAIT-HAIR-01, depends
on P2-PORTRAIT-SURFACE-01 and P2-CLOTH-NORMAL-01, and remains pending with every
acceptance value false and implementation_started=false.

Its finite plan binds the retained source, pose, four cameras, settings and gap
measurements before editing, tests at most three declared owned candidates, and
requires preservation of the face, paint, rig and other attachments through
native, independently read GLB and fresh portable consumers. The new work index
is explicitly admitted only as continuation metadata in this publication's
completed portrait scope. No new hair implementation is generated.

## Output and storage behavior

publication_root is configurable. Its default is
/workspace/library-files/imaginery-task-5e2d/publication-files. It should remain
on the disk-backed mount. The isolated repository defaults to
/home/agent/imaginery-5e2d/repo.

All generated wrappers are under evidence/progress20/proofs/. Their covers,
inputs, implementation identity and basis kind are exactly the same as their
registered control entries. P1-AUDIT and GUARD-VERIFICATION keep their complete
original input-based entries, receipt hashes and all input hashes. The old e502
application wrapper files remain untouched and are replaced only in the current
control registry. Every replaced metadata file is retained byte-for-byte under
evidence/progress20/inherited-metadata/ before its new content is written.

The generator writes wrappers, control, version, execution index, five existing
work indexes, the pending hair work index, README and MASTER_GOAL into both the
isolated repo and publication staging. It stages all new direct evidence inputs
under publication_root. Archive parts use hardlinks and must already be on the
same filesystem as publication_root; they are never bulk-copied into /home.
Only compact non-archive inputs of at most 512 KiB each are also copied to the
isolated repo, within a default total 8 MiB budget. Thus the isolated repo is not
a complete guard root for bulk evidence. The report's materialized_source field
gives the correct disk-backed file for every direct input in the final sparse
guard stage.

Historical receipt inputs may resolve through the isolated checkout's existing
directory symlinks to the original read-only evidence. They are authenticated
without writes. The report includes immutable_guard_input_origins for the two
original input-based receipts and their declared inputs. All write destinations
use a separate containment check and must resolve inside the isolated repo or
publication root.

The version is progress.20 only with the supplied exact a3360a5 parent. An
upstream change requires a new owner reconciliation. The generator performs no
remote query or mutation. It records prepared_for_publication and makes no claim
that the final guard, hosted CI or remote publication has run. full_P1_complete
is true; full_P2_complete and product_accepted stay false.

## Owner invocation after all final files are sealed

Read-only validation and plan:

python reconcile_progress20.py --manifest final-manifest.json --report plan.json

Apply the fully validated metadata once:

python reconcile_progress20.py --manifest final-manifest.json --apply --report applied.json

Use the existing project Python runtime and PYTHONDONTWRITEBYTECODE=1. Report
paths must be new and outside both repository and publication roots. The
generator rejects an existing hair work index, so it cannot silently reapply
over a previous reconciliation. A failed validation writes no repository or
publication output. The final exact-base guard remains the owner's separate
step using guard-preparation/prepare_sparse_guard_stage.py and the direct input
origins in the apply report.

readme_images is optional. Each item names an actual mapped PNG/JPEG/WebP path
and an alt string. No synthetic images are created by this generator.
