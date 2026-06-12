"""Behavior tests for the pure guidance/geometry helpers in spectra_guidance.

These assertions encode the *actual* behavior of the original inline logic in
main.py's hand_to_object_finder / perform_ocr_and_speak / text_to_speech /
process_request, verified against a runtime probe. They use no ML models, no
network, no GPU, and no heavy imports.
"""

import math

import pytest

import spectra_guidance as g


# ---------------------------------------------------------------------------
# direction_index / direction_label
#
# Image coordinates: x grows right, y grows DOWN. The vertical delta is negated
# inside the helper so an object higher in the frame (smaller y) reads as "up".
# Hand is fixed at (100, 100) in these cardinal/diagonal cases.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "obj_x,obj_y,expected",
    [
        (200, 100, "directly right"),   # same row, to the right
        (0, 100, "directly left"),      # same row, to the left
        (100, 0, "directly up"),        # smaller y => higher in frame => up
        (100, 200, "directly down"),    # larger y => lower in frame => down
        (200, 0, "up and right"),       # 45 degrees
        (0, 0, "up and left"),          # 135 degrees
        (200, 200, "down and right"),   # -45 degrees
        (0, 200, "down and left"),      # -135 degrees
    ],
)
def test_direction_label_cardinals_and_diagonals(obj_x, obj_y, expected):
    assert g.direction_label(obj_x, obj_y, 100, 100) == expected


def test_direction_index_matches_label_ordering():
    # The label is just DIRECTIONS indexed by direction_index.
    idx = g.direction_index(200, 100, 100, 100)
    assert idx == 0
    assert g.DIRECTIONS[idx] == g.direction_label(200, 100, 100, 100)


def test_direction_index_always_in_range_for_a_grid_of_offsets():
    # Whatever the offset, the index must be a valid 0..7 index into DIRECTIONS.
    for dx in range(-300, 301, 37):
        for dy in range(-300, 301, 37):
            idx = g.direction_index(100 + dx, 100 + dy, 100, 100)
            assert 0 <= idx < len(g.DIRECTIONS)


def test_direction_coincident_point_is_directly_right():
    # atan2(0, 0) == 0 -> index 0 -> "directly right". Documented edge case.
    assert g.direction_label(100, 100, 100, 100) == "directly right"


def test_direction_is_scale_invariant_along_a_ray():
    # Points along the same ray from the hand quantize to the same direction.
    near = g.direction_label(110, 90, 100, 100)
    far = g.direction_label(300, -100, 100, 100)
    assert near == far == "up and right"


def test_direction_label_uses_negated_vertical_axis():
    # Concretely confirm the y-axis negation: a purely-downward screen vector
    # (object below the hand) is reported as "directly down", not "up".
    assert g.direction_label(100, 500, 100, 100) == "directly down"


# ---------------------------------------------------------------------------
# pixel_distance
# ---------------------------------------------------------------------------
def test_pixel_distance_3_4_5_triangle():
    assert g.pixel_distance(103, 104, 100, 100) == pytest.approx(5.0)


def test_pixel_distance_zero_when_coincident():
    assert g.pixel_distance(50, 50, 50, 50) == 0.0


def test_pixel_distance_is_symmetric():
    assert g.pixel_distance(10, 20, 200, 90) == pytest.approx(
        g.pixel_distance(200, 90, 10, 20)
    )


def test_pixel_distance_matches_math_hypot():
    assert g.pixel_distance(140, 60, 100, 100) == pytest.approx(math.hypot(40, -40))


# ---------------------------------------------------------------------------
# guidance_message
#
# Three-way branch:
#   1. depth_difference >= 80 AND hand further than object  -> "Move ... forward"
#   2. depth_difference <= 30 AND pixel_dist <= 150         -> "within reach"
#   3. otherwise                                            -> bare direction
# ---------------------------------------------------------------------------
def test_guidance_move_forward_when_far_and_hand_behind_object():
    msg = g.guidance_message(
        "cup", "directly right", hand_depth=10, object_depth=100, pixel_dist=50
    )
    assert msg == "Move your hand forward towards the cup, which is directly right of your hand."


def test_guidance_far_but_hand_closer_falls_through_to_direction():
    # depth diff is large but hand_depth > object_depth, so the "forward" branch
    # does NOT fire; near branch also fails -> bare direction.
    msg = g.guidance_message(
        "cup", "directly right", hand_depth=100, object_depth=10, pixel_dist=50
    )
    assert msg == "The cup is directly right of your hand."


def test_guidance_within_reach_when_near_depth_and_close_pixels():
    msg = g.guidance_message(
        "bottle", "up and left", hand_depth=100, object_depth=110, pixel_dist=100
    )
    assert msg == "The bottle is within reach, up and left of your hand."


def test_guidance_near_depth_but_far_pixels_is_bare_direction():
    msg = g.guidance_message(
        "bottle", "up and left", hand_depth=100, object_depth=110, pixel_dist=300
    )
    assert msg == "The bottle is up and left of your hand."


def test_guidance_mid_depth_difference_is_bare_direction():
    # depth diff 50 is between the near (30) and far (80) thresholds.
    msg = g.guidance_message(
        "remote", "directly up", hand_depth=100, object_depth=150, pixel_dist=20
    )
    assert msg == "The remote is directly up of your hand."


def test_guidance_forward_branch_at_exact_far_threshold():
    # depth_difference == 80 satisfies ">= 80"; hand is behind the object.
    msg = g.guidance_message(
        "cup", "directly right", hand_depth=20, object_depth=100, pixel_dist=50
    )
    assert msg.startswith("Move your hand forward towards the cup")


def test_guidance_within_reach_at_exact_near_and_pixel_thresholds():
    # depth_difference == 30 and pixel_dist == 150 both satisfy "<=".
    msg = g.guidance_message(
        "cup", "directly right", hand_depth=100, object_depth=130, pixel_dist=150
    )
    assert msg == "The cup is within reach, directly right of your hand."


def test_guidance_forward_branch_takes_precedence_over_reach():
    # Far depth diff with hand behind => forward branch wins even if pixels close.
    msg = g.guidance_message("cup", "directly left", hand_depth=0, object_depth=200, pixel_dist=10)
    assert msg.startswith("Move your hand forward")


def test_guidance_thresholds_have_expected_values():
    # Guard against an accidental retune of the documented constants.
    assert g.DEPTH_THRESHOLD_FAR == 80
    assert g.DEPTH_THRESHOLD_NEAR == 30
    assert g.PIXEL_DISTANCE_THRESHOLD_REACH == 150


def test_guidance_accepts_numpy_like_string_depths():
    # Depths arrive as numpy scalars in production; floats/ints must work and the
    # helper float()-coerces them. Strings that look numeric also coerce.
    msg = g.guidance_message(
        "cup", "directly right", hand_depth="10", object_depth="100", pixel_dist=50
    )
    assert msg.startswith("Move your hand forward")


# ---------------------------------------------------------------------------
# assemble_ocr_text
#
# EasyOCR readtext output is a list of (bbox, text, confidence) tuples.
# ---------------------------------------------------------------------------
def _ocr(*texts):
    bbox = [[0, 0], [1, 0], [1, 1], [0, 1]]
    return [(bbox, t, 0.9) for t in texts]


def test_assemble_ocr_joins_fragments_with_single_space():
    assert g.assemble_ocr_text(_ocr("Hello", "World")) == "Hello World"


def test_assemble_ocr_single_fragment():
    assert g.assemble_ocr_text(_ocr("STOP")) == "STOP"


def test_assemble_ocr_empty_list_returns_no_text_message():
    assert g.assemble_ocr_text([]) == "No text found in the image."


def test_assemble_ocr_all_empty_strings_returns_no_text_message():
    # Joining empty strings yields "" (and " " for two), but the guard only
    # triggers the message when the joined result is falsy. One empty fragment
    # -> "" -> message.
    assert g.assemble_ocr_text(_ocr("")) == "No text found in the image."


def test_assemble_ocr_preserves_fragment_order():
    assert g.assemble_ocr_text(_ocr("one", "two", "three")) == "one two three"


# ---------------------------------------------------------------------------
# extract_object_query
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "query,expected",
    [
        ("find the cup", "cup"),
        ("where is the remote", "remote"),
        ("Identify object location bottle", "bottle"),
        ("find the red mug on the table", "red mug on the table"),
    ],
)
def test_extract_object_query_strips_known_prefixes(query, expected):
    assert g.extract_object_query(query) == expected


def test_extract_object_query_falls_back_to_full_query_when_only_boilerplate():
    # Stripping "Identify object location" leaves nothing -> fall back to original.
    assert g.extract_object_query("Identify object location") == "Identify object location"


def test_extract_object_query_bare_find_the_falls_back():
    # "find the" -> "" after replace+strip -> fall back to the original string.
    assert g.extract_object_query("find the") == "find the"


def test_extract_object_query_empty_string_falls_back_to_empty():
    assert g.extract_object_query("") == ""


def test_extract_object_query_unrelated_text_is_unchanged():
    assert g.extract_object_query("the keys") == "the keys"


# ---------------------------------------------------------------------------
# should_skip_tts
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["", None])
def test_should_skip_tts_for_empty_or_none(text):
    assert g.should_skip_tts(text) is True


def test_should_skip_tts_for_error_messages():
    assert g.should_skip_tts("Error performing text recognition.") is True
    assert g.should_skip_tts("Error analyzing the image.") is True


def test_should_not_skip_tts_for_normal_text():
    assert g.should_skip_tts("The cup is to your left.") is False


def test_should_not_skip_tts_for_no_text_found_message():
    # The "No text found" message is a legitimate spoken response, not an error.
    assert g.should_skip_tts("No text found in the image.") is False
