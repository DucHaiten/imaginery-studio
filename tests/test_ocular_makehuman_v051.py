"""Source topology witnesses must survive actual UV seam duplication."""
import numpy as np
import pytest

from imaginery.ocular_makehuman import _retained_faces, _rim_correspondence, _split_rim


def test_socket_faces_resolve_each_original_triangle_through_uv_duplicates():
    original = np.array([[0, 1, 2], [0, 2, 3]])
    # Two source corners gained explicit UV duplicates in the second face.
    source_vertices = np.array([0, 1, 2, 3, 0, 2, 8])
    current = np.array([[4, 5, 3], [1, 6, 2], [0, 1, 2]])
    assert np.array_equal(_retained_faces(original, source_vertices, current), [0, 2])


@pytest.mark.parametrize('changed', [np.array([[0, 1, 2]]),
    np.array([[0, 1, 2], [4, 5, 3], [0, 1, 2]])])
def test_socket_missing_or_repeated_triangle_is_not_a_complete_source_region(changed):
    with pytest.raises(ValueError, match='exactly once'):
        _retained_faces(np.array([[0, 1, 2], [0, 2, 3]]), np.array([0, 1, 2, 3, 0, 2]), changed)


def test_rim_correspondence_retains_all_uv_seam_vertices_in_source_order():
    representatives, groups = _rim_correspondence(np.array([10, 13, 12, 11]),
        np.array([10, 11, 12, 13, 10, 12]))
    assert representatives.tolist() == [0, 3, 2, 1]
    assert [group.tolist() for group in groups] == [[0, 4], [3], [2, 5], [1]]
    with pytest.raises(ValueError, match='omits'):
        _rim_correspondence(np.array([10, 99, 11]), np.array([10, 11, 12]))


def test_rim_arcs_are_ordered_geometrically_with_shared_canthus_ownership():
    points = np.array([[-2., 0., 0.], [-1., 0., 1.], [0., 0., 1.5], [1., 0., 1.],
                       [2., 0., 0.], [1., 0., -.7], [0., 0., -1.], [-1., 0., -.7]])
    for cycle in (np.arange(8), np.roll(np.arange(8), 3), np.arange(8)[::-1]):
        upper, lower = _split_rim(cycle, points, np.array([1., 0., 0.]), np.array([0., 0., 1.]))
        assert upper.tolist() == [0, 1, 2, 3, 4]
        assert lower.tolist() == [0, 7, 6, 5, 4]
        assert set(upper) & set(lower) == {0, 4}


def test_rim_repeated_vertex_cannot_silently_define_two_lid_interiors():
    with pytest.raises(ValueError, match='simple source cycle'):
        _split_rim([0, 1, 2, 1], np.zeros((3, 3)), [1, 0, 0], [0, 0, 1])
