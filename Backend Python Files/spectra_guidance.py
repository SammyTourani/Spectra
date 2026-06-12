"""Pure, dependency-free guidance/geometry helpers for the Spectra backend.

These functions hold the spoken-guidance logic that turns raw detector output
(bounding-box centers, hand-wrist pixel coordinates, relative depth values, and
OCR fragments) into the short phrases the iOS client reads aloud.

They are intentionally free of any heavy / hardware-bound dependency (torch,
ultralytics, mediapipe, easyocr, opencv, openai, ...). ``main.py`` imports and
calls them, so the runtime behavior is identical to the original inline code;
keeping them here lets the logic be unit-tested on a plain CI runner with no
ML models, no network, and no GPU.

Tuning constants below are the relative-depth thresholds used by the original
``hand_to_object_finder``; Depth-Anything-V2 emits relative (not metric) depth,
where a larger value generally means closer to the camera.
"""

import math

# Spoken direction labels, ordered to match 45-degree segments starting from
# "directly right" and rotating counter-clockwise.
DIRECTIONS = [
    "directly right",
    "up and right",
    "directly up",
    "up and left",
    "directly left",
    "down and left",
    "directly down",
    "down and right",
]

# Relative-depth / pixel-distance tuning thresholds (see module docstring).
DEPTH_THRESHOLD_FAR = 80
DEPTH_THRESHOLD_NEAR = 30
PIXEL_DISTANCE_THRESHOLD_REACH = 150


def direction_index(object_center_x, object_center_y, hand_x, hand_y):
    """Return the index into :data:`DIRECTIONS` for the object relative to the hand.

    Image coordinates: x grows to the right, y grows downward. The vertical
    delta is negated so that an object higher in the frame (smaller y) maps to
    an "up" direction. The angle is quantized into eight 45-degree segments.
    """
    dx = object_center_x - hand_x
    dy = object_center_y - hand_y
    angle_radians = math.atan2(-dy, dx)
    angle_segment = math.pi / 4
    angle_index = round(angle_radians / angle_segment) % 8
    return (int(angle_index) + 8) % 8


def direction_label(object_center_x, object_center_y, hand_x, hand_y):
    """Return the spoken direction string for the object relative to the hand."""
    return DIRECTIONS[direction_index(object_center_x, object_center_y, hand_x, hand_y)]


def pixel_distance(object_center_x, object_center_y, hand_x, hand_y):
    """Euclidean pixel distance between the object center and the hand wrist."""
    dx = object_center_x - hand_x
    dy = object_center_y - hand_y
    return math.sqrt(dx ** 2 + dy ** 2)


def guidance_message(target_object_name, direction_str, hand_depth, object_depth, pixel_dist):
    """Compose the spoken guidance phrase for a located object.

    Mirrors the three-way branch of the original ``hand_to_object_finder``:

    * If the hand and object are far apart in depth *and* the hand is further
      from the camera than the object, tell the user to move forward.
    * Else if they are close in depth *and* close in pixels, the object is
      within reach.
    * Otherwise just announce the direction.
    """
    depth_difference = abs(float(hand_depth) - float(object_depth))

    if depth_difference >= DEPTH_THRESHOLD_FAR and float(hand_depth) < float(object_depth):
        return (
            f"Move your hand forward towards the {target_object_name}, "
            f"which is {direction_str} of your hand."
        )
    if depth_difference <= DEPTH_THRESHOLD_NEAR and pixel_dist <= PIXEL_DISTANCE_THRESHOLD_REACH:
        return f"The {target_object_name} is within reach, {direction_str} of your hand."
    return f"The {target_object_name} is {direction_str} of your hand."


def assemble_ocr_text(ocr_result):
    """Join EasyOCR fragments into one string.

    ``ocr_result`` is EasyOCR's ``readtext`` output: a list of
    ``(bbox, text, confidence)`` tuples. Returns the space-joined text, or a
    fixed "no text" message when nothing readable was found.
    """
    extracted_text = " ".join([fragment[1] for fragment in ocr_result])
    if not extracted_text:
        return "No text found in the image."
    return extracted_text


def extract_object_query(query):
    """Strip the intent boilerplate from a query to isolate the object name.

    Removes the recognized command prefixes; if that leaves nothing, falls
    back to the original query so the downstream matcher still has something
    to work with.
    """
    object_query = (
        query.replace("Identify object location", "")
        .replace("find the", "")
        .replace("where is the", "")
        .strip()
    )
    if not object_query:
        object_query = query
    return object_query


def should_skip_tts(text):
    """Whether text-to-speech should be skipped for this text.

    True for empty/None text or for an internal error message (which starts
    with "Error"), matching the original guard in ``text_to_speech``.
    """
    return (not text) or text.startswith("Error")
