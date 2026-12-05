# 🎾 PadelEngine - Critical Fixes Implementation Plan

**Date:** March 20, 2026
**Priority:** CRITICAL
**Goal:** Fix player positioning, video display, and ensure 100% real CV data

---

## 📋 ISSUES IDENTIFIED

### 1. Player Positioning Issues ❌
- **Current:** Free drag-drop allows any player in any slot
- **Problem:** Can mismatch teams (Team 1 player in Team 2 slot)
- **Required:** 
  - Team 1 players ONLY in near court slots
  - Team 2 players ONLY in far court slots
  - Small player cards with details in each slot

### 2. Video Not Displaying ❌
- **Calibration:** Video/frame not showing
- **Live Dashboard:** Video not rendering
- **Cause:** File path issues, MEDIA_URL not resolving

### 3. alpha123.mp4 Processing ❌
- **File exists:** `/Users/oguntayo/Documents/PadelEngine/alpha123.mp4` (70MB)
- **Required:** Upload and process with real CV pipeline
- **Test:** 30-second comprehensive tracking test

### 4. Frontend Data Integrity ❌
- **Required:** 100% API data, NO fallbacks
- **Trackers:** Must show real CV detections only
- **KPIs:** Must be 100% accurate from real processing

---

## 🔧 IMPLEMENTATION PLAN

### Phase 1: Fix Player Positioning (30 min)

**File:** `frontend/src/components/PlayerPositioningStep.tsx`

**Changes:**
1. Split roster into Team 1 and Team 2
2. Team 1 players can ONLY drag to near court slots
3. Team 2 players can ONLY drag to far court slots
4. Add visual team indicators
5. Show player details in small cards

**New UI:**
```
┌─────────────────────────────────────────┐
│  TEAM 1 (Near Side)    TEAM 2 (Far)    │
│  ┌────┐ ┌────┐        ┌────┐ ┌────┐   │
│  │ P1 │ │ P2 │        │ P3 │ │ P4 │   │
│  └────┘ └────┘        └────┘ └────┘   │
│     ↓                      ↓           │
│  Near Slots            Far Slots       │
└─────────────────────────────────────────┘
```

### Phase 2: Fix Video Display (30 min)

**Files:**
- `frontend/src/components/LiveDashboard.tsx`
- `frontend/src/components/CourtCalibration.tsx`

**Changes:**
1. Fix `calibrationFrame` state to use blob URL for uploaded files
2. Fix video element `src` attribute
3. Ensure MEDIA_BASE URL is correct (http://localhost:8000)
4. Add video load error handling
5. Test with alpha123.mp4

### Phase 3: Upload & Process alpha123.mp4 (45 min)

**Backend:** `backend/app/api/v1/routers/sse.py`

**Steps:**
1. Create upload endpoint for local files
2. Copy alpha123.mp4 to storage directory
3. Create match record
4. Run CV pipeline:
   - Stage 1: Ingestion (extract frames)
   - Stage 2: Court detection
   - Stage 3: Ball tracking (TrackNet)
   - Stage 4: Player tracking (YOLO+ByteTrack)
   - Stage 5: Pose estimation
   - Stage 6: Event recognition
   - Stage 7: Analytics
5. Store results in database
6. Stream via SSE

**Test:** Process first 30 seconds (900 frames at 30fps)

### Phase 4: Remove ALL Fallbacks (30 min)

**Files:**
- `frontend/src/components/LiveDashboard.tsx`
- `backend/app/api/v1/routers/sse.py`

**Changes:**
1. Remove any remaining dummy data generation
2. Remove fallback tracking intervals
3. Show ERROR state when CV unavailable
4. Verify all data comes from API/SSE
5. Add data validation

### Phase 5: Verify Data Accuracy (30 min)

**Checks:**
1. Ball tracker shows real YOLO/TrackNet detections
2. Player boxes show real YOLO+ByteTrack
3. Speed calculated from real ball position delta
4. Distance from real player movement
5. Shot events from real event recognition
6. All KPIs from database analytics

---

## 📝 ACCEPTANCE CRITERIA

### Player Positioning ✅
- [ ] Team 1 players only fit in near slots
- [ ] Team 2 players only fit in far slots
- [ ] Cannot drop wrong team player
- [ ] Player cards show name + photo/avatar
- [ ] Visual team color coding (blue/green)

### Video Display ✅
- [ ] Calibration shows video frame
- [ ] Live dashboard shows video
- [ ] alpha123.mp4 loads correctly
- [ ] Video plays in sync with CV data

### CV Processing ✅
- [ ] alpha123.mp4 uploaded successfully
- [ ] 30-second processing completes
- [ ] Ball tracking data in database
- [ ] Player tracking data in database
- [ ] Event detection working
- [ ] Analytics calculated

### Data Integrity ✅
- [ ] Zero dummy data in frontend
- [ ] All trackers from real CV
- [ ] All KPIs from real analytics
- [ ] Error state when CV fails
- [ ] No silent fallbacks

---

## 🚀 EXECUTION ORDER

1. **Fix PlayerPositioningStep.tsx** (team-locked slots)
2. **Fix video display** in LiveDashboard
3. **Upload alpha123.mp4** to backend storage
4. **Create test endpoint** for 30-sec processing
5. **Remove all fallback code** from frontend
6. **Test end-to-end** with alpha123.mp4
7. **Verify data accuracy** (trackers, KPIs)

---

## ⏱️ TIME ESTIMATE

- Phase 1: 30 min
- Phase 2: 30 min
- Phase 3: 45 min
- Phase 4: 30 min
- Phase 5: 30 min
- **Total: 2.75 hours**

---

## 🎯 SUCCESS METRICS

1. **Player Positioning:** 100% team-locked, no mismatches
2. **Video Display:** 100% visibility in calibration & live
3. **CV Processing:** 30 seconds of alpha123.mp4 processed
4. **Data Accuracy:** 100% real CV data, zero fallbacks
5. **Tracker Accuracy:** Real ball/player positions only
6. **KPI Accuracy:** Real speed/distance/shots from CV

---

**Ready to execute. Let me know which phase to start with.**
