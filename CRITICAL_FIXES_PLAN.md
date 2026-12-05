# PadelEngine - CRITICAL FIXES PLAN

## ROOT ISSUES IDENTIFIED:

### 1. VIDEO UPLOAD FLOW BROKEN
**Current:** Upload just saves file, no frame extraction
**Required:** 
- Upload video → Extract first frame → Show for calibration
- Backend needs `/api/v1/videos/upload-and-extract` endpoint
- Frontend needs to wait for frame extraction

### 2. COURT CALIBRATION NOT SHOWING VIDEO FRAME
**Current:** Calibration on blank/placeholder
**Required:**
- Show actual first frame from uploaded video
- Calibration points bounded to frame container
- Proper 16:9 aspect ratio

### 3. PLAYER POSITIONING IGNORES TEAMS
**Current:** Just assigns P1-P4 randomly
**Required:**
- Team 1: P1, P2 (near side)
- Team 2: P3, P4 (far side)
- Proper court positioning (near/far sides)

### 4. LIVE TRACKING COMPLETELY STATIC
**Current:** Fake sine/cosine movement
**Required:**
- REAL CV pipeline integration
- Ball tracking from YOLO + Kalman
- Player tracking from DeepSORT
- Shot detection from event recognition
- Accurate speed/distance calculations

## IMPLEMENTATION PLAN:

### Phase 1: Video Upload & Frame Extraction (30 min)
1. Add backend endpoint: `POST /api/v1/videos/upload-and-extract`
2. Extract first frame using OpenCV
3. Return frame URL for calibration
4. Frontend waits for extraction complete

### Phase 2: Court Calibration on Video Frame (20 min)
1. Load extracted frame as calibration background
2. Proper 16:9 container
3. Bounded click detection
4. Show frame during calibration

### Phase 3: Team-Based Player Positioning (20 min)
1. Team 1 (P1, P2) - Near side (bottom of court)
2. Team 2 (P3, P4) - Far side (top of court)
3. Visual court diagram showing sides
4. Proper assignment validation

### Phase 4: REAL CV Tracking Integration (40 min)
1. Connect to actual CV SSE stream
2. Ball tracking with YOLO + Kalman filter
3. Player tracking with DeepSORT
4. Shot event detection
5. Accurate physics calculations
6. Real speed/distance metrics

### Phase 5: UI Polish (20 min)
1. Compact, professional design
2. No border radius (sharp corners)
3. Real-time KPI updates
4. Player heatmaps with actual data
5. Proper error handling

## EXECUTION:

Executing Phase 1-5 now...
