# Values from face_rec.FaceObservation. The ID is not a unique person key.
# A guest ID is local to this frame and can equal a known person's track_id.
uint64 track_id
string identity
bool is_known
uint64 guest_id  # 0 when absent
float32 confidence
float32 similarity
bool is_frontal
# Pixels in the source image, origin top left. bbox = x, y, width, height.
float32[4] bbox
float32[2] face_center
float32[10] landmarks  # five (x, y) pairs in face_rec order
# Camera-relative radians, positive left and up. No range estimate.
float32 azimuth_rad
float32 elevation_rad
float32 raw_azimuth_rad
float32 raw_elevation_rad
