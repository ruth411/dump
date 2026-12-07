# Dump — Agent & Project Specification

> **Last updated:** 2026-12-03
> **Status:** Pre-development / Design phase
> **Platform:** iOS (iPhone)

---

## 1. What is Dump?

Dump is an iPhone app for group trip photo sharing. After a trip, everyone dumps their photos into a shared trip album. Dump's AI automatically detects duplicates, recognizes faces, clusters them by person, and gives each participant a personalized gallery of only the photos they appear in.

**One-liner:** *Create a trip. Share a link. Everyone dumps their photos. Get back only the ones you're in.*

---

## 2. Problem

After any group trip, the same chaos unfolds:
- 1,200 photos scattered across 6 people's phones
- Shared via iCloud links, WhatsApp, AirDrop — all expiring, compressed, or lost
- Nobody wants to scroll through 1,200 photos to find the 80 they're actually in
- Dozens of near-duplicate shots of the same sunset from different phones
- Photos never get organized — they sit in camera rolls forever

---

## 3. Competitive Landscape

### Why existing solutions fall short

| Category | Examples | Gap |
|---|---|---|
| **Personal organizers** | Face Group, Face Folder, EASY, Cluster Cleanup | Sort YOUR camera roll — no group sharing, no trip concept |
| **Event/pro platforms** | Waldo ($300), Kwikpic (3.4★) | Built for photographers at weddings/corporate — overkill, expensive, bad UX for friend groups |
| **Peer-to-peer sharing** | PicSee (closest competitor) | No central album, forced "give to get" barter mechanic, no dedup, no trip concept |
| **Built-in tools** | Apple Photos People, Google Photos | Face recognition exists but no group distribution — everyone still has to manually share |
| **Dead** | Facebook Moments | Discontinued — validated the concept, never nailed the UX |

### Dump's differentiation
1. **Trip-first UX** — not event/wedding, not personal cleanup. Built for friend group trips.
2. **Central dump zone** — one shared pool, not peer-to-peer. Everyone uploads, AI distributes.
3. **Cross-contributor dedup** — 6 people photograph the same waterfall? Dump catches it.
4. **No barter mechanic** — you get your photos because you're in them, not because you traded.
5. **Privacy-first** — on-device face embedding generation, server never sees raw face data.

---

## 4. Core Features

### MVP (v1.0)

- [ ] **Trip creation** — create a trip with a name, date range, and cover photo
- [ ] **Invite link** — shareable link/QR code to join a trip (no account required to view, account required to claim photos)
- [ ] **Photo upload** — bulk upload from camera roll, filtered by date range of the trip
- [ ] **Duplicate detection** — perceptual hashing (pHash + dHash) to find near-duplicate photos across all contributors
- [ ] **Face detection** — detect faces in every uploaded photo using Apple Vision (on-device) + server-side fallback
- [ ] **Face clustering** — group detected faces into person clusters using embedding similarity (DBSCAN or Chinese Whispers)
- [ ] **Face claiming** — each user "claims" their face cluster during onboarding or first trip
- [ ] **Personal gallery** — each user sees only photos they appear in, with duplicate groups collapsed
- [ ] **Bulk download** — download all your photos at full resolution
- [ ] **Trip feed** — chronological view of all trip photos (optional browse)

### v1.1

- [ ] **Smart highlights** — AI picks the best photo from each duplicate group (sharpness, composition, faces visible)
- [ ] **Solo shots** — dedicated tab for photos where only you appear
- [ ] **Group shots** — photos with 3+ trip members
- [ ] **Reactions** — react to photos (❤️, 😂, 🔥)
- [ ] **Photo timeline** — map view of where photos were taken (EXIF GPS)

### v2.0

- [ ] **Auto-import from iCloud shared links** — paste an iCloud link, Dump pulls the photos
- [ ] **Video support** — short clips included in the trip dump
- [ ] **Shared album export** — export your gallery back to Apple Photos as an album
- [ ] **Cross-trip face memory** — recognize the same people across multiple trips
- [ ] **Widgets** — iOS widget showing trip highlights or "on this day" memories

---

## 5. Architecture

### High-Level System Design

```
┌─────────────────────────────────────────────────────┐
│                   iOS App (Swift/SwiftUI)            │
│                                                     │
│  ┌─────────┐  ┌──────────┐  ┌────────────────────┐  │
│  │  Trip    │  │  Upload  │  │  Face Embedding    │  │
│  │  Mgmt   │  │  Queue   │  │  (Apple Vision)    │  │
│  └────┬────┘  └────┬─────┘  └────────┬───────────┘  │
│       │            │                 │               │
└───────┼────────────┼─────────────────┼───────────────┘
        │            │                 │
        ▼            ▼                 ▼
┌─────────────────────────────────────────────────────┐
│                    API Gateway                       │
│                (FastAPI / Python)                    │
├─────────────┬──────────────┬────────────────────────┤
│  Trip       │  Photo       │  Face                  │
│  Service    │  Service     │  Service               │
│             │              │                        │
│  - CRUD     │  - Upload    │  - Embedding storage   │
│  - Invites  │  - pHash     │  - Clustering (DBSCAN) │
│  - Members  │  - Dedup     │  - Claim management    │
│             │  - Metadata  │  - Gallery generation  │
└──────┬──────┴──────┬───────┴───────────┬────────────┘
       │             │                   │
       ▼             ▼                   ▼
  ┌─────────┐  ┌──────────┐       ┌───────────┐
  │PostgreSQL│  │  S3 /    │       │  Redis     │
  │          │  │  Minio   │       │  (Queue +  │
  │ - Users  │  │          │       │   Cache)   │
  │ - Trips  │  │ - Photos │       │            │
  │ - Faces  │  │ - Thumbs │       │ - Jobs     │
  │ - Claims │  │          │       │ - Sessions │
  └──────────┘  └──────────┘       └────────────┘
```

### Processing Pipeline

```
Photo uploaded
    │
    ├── 1. Generate perceptual hash (pHash + dHash)
    │       └── Compare against existing hashes in trip
    │           └── If similarity > threshold → mark as duplicate group
    │
    ├── 2. Extract EXIF metadata (timestamp, GPS, camera)
    │
    ├── 3. Face detection (Apple Vision on-device, or server fallback)
    │       └── For each face:
    │           ├── Crop face region
    │           ├── Generate 128/512-dim embedding
    │           └── Send embedding to server (NOT the face image)
    │
    └── 4. Server-side clustering
            └── Compare embedding against existing clusters
                ├── Match found → assign to cluster
                └── No match → create new cluster
```

---

## 6. Tech Stack

### iOS App
- **Language:** Swift 5.9+
- **UI Framework:** SwiftUI
- **Minimum iOS:** 17.0
- **Face Detection:** Apple Vision framework (`VNDetectFaceRectanglesRequest`, `VNGenerateFaceEmbeddingsRequest` or custom CoreML model)
- **Image Hashing:** On-device pHash computation using CoreImage / Accelerate
- **Networking:** Swift Concurrency (async/await) + URLSession
- **Local Storage:** SwiftData (or Core Data if needed)
- **Image Loading:** Nuke or Kingfisher for async image loading + caching
- **Photo Access:** PhotosUI / PHPickerViewController

### Backend
- **Language:** Python 3.12+
- **Framework:** FastAPI
- **Database:** PostgreSQL 16 with pgvector extension (for embedding similarity search)
- **Object Storage:** AWS S3 (MinIO for local dev)
- **Task Queue:** Celery + Redis
- **Face Embeddings:** InsightFace (ArcFace model) as server-side fallback
- **Image Hashing:** `imagehash` library (pHash, dHash, aHash)
- **Clustering:** scikit-learn DBSCAN or HDBSCAN
- **Auth:** JWT tokens (access + refresh)
- **API Docs:** Auto-generated via FastAPI OpenAPI

### Infrastructure
- **Hosting:** AWS (ECS or EC2) or Railway/Render for MVP
- **CDN:** CloudFront for photo delivery
- **CI/CD:** GitHub Actions
- **Monitoring:** Sentry (iOS + backend)

---

## 7. Data Models

### Core Entities

```
User
├── id: UUID
├── email: String
├── display_name: String
├── avatar_url: String?
├── created_at: DateTime
└── face_cluster_ids: [UUID]  // claimed face clusters

Trip
├── id: UUID
├── name: String
├── description: String?
├── cover_photo_id: UUID?
├── date_start: Date
├── date_end: Date
├── invite_code: String (unique, 8-char)
├── created_by: UUID → User
├── created_at: DateTime
└── members: [TripMember]

TripMember
├── id: UUID
├── trip_id: UUID → Trip
├── user_id: UUID → User
├── role: enum (owner, member)
└── joined_at: DateTime

Photo
├── id: UUID
├── trip_id: UUID → Trip
├── uploaded_by: UUID → User
├── s3_key: String
├── thumbnail_s3_key: String
├── phash: String (perceptual hash)
├── dhash: String (difference hash)
├── duplicate_group_id: UUID?  // null if unique
├── width: Int
├── height: Int
├── file_size_bytes: Int
├── taken_at: DateTime? (from EXIF)
├── latitude: Double? (from EXIF)
├── longitude: Double? (from EXIF)
├── camera_model: String?
├── uploaded_at: DateTime
└── faces: [FaceDetection]

FaceDetection
├── id: UUID
├── photo_id: UUID → Photo
├── bounding_box: JSON {x, y, w, h}  // normalized 0-1
├── embedding: vector(512)  // pgvector
├── cluster_id: UUID? → FaceCluster
└── confidence: Float

FaceCluster
├── id: UUID
├── trip_id: UUID → Trip
├── representative_face_id: UUID → FaceDetection  // best quality face
├── claimed_by: UUID? → User
├── face_count: Int
└── created_at: DateTime

DuplicateGroup
├── id: UUID
├── trip_id: UUID → Trip
├── best_photo_id: UUID? → Photo  // AI-picked best
└── photo_count: Int
```

---

## 8. API Endpoints

### Auth
```
POST   /api/v1/auth/register
POST   /api/v1/auth/login
POST   /api/v1/auth/refresh
POST   /api/v1/auth/apple    # Sign in with Apple
```

### Trips
```
POST   /api/v1/trips                    # Create trip
GET    /api/v1/trips                    # List my trips
GET    /api/v1/trips/:id               # Get trip details
PUT    /api/v1/trips/:id               # Update trip
DELETE /api/v1/trips/:id               # Delete trip
POST   /api/v1/trips/:id/join          # Join via invite code
GET    /api/v1/trips/:id/members       # List members
```

### Photos
```
POST   /api/v1/trips/:id/photos        # Upload photos (multipart, batch)
GET    /api/v1/trips/:id/photos        # List all trip photos (paginated)
GET    /api/v1/trips/:id/photos/mine   # My personalized gallery
GET    /api/v1/trips/:id/photos/dupes  # Duplicate groups
GET    /api/v1/photos/:id             # Get photo details + download URL
DELETE /api/v1/photos/:id             # Delete photo (uploader only)
```

### Faces
```
GET    /api/v1/trips/:id/faces         # List face clusters for trip
POST   /api/v1/faces/:cluster_id/claim # Claim a face cluster
DELETE /api/v1/faces/:cluster_id/claim # Unclaim
POST   /api/v1/faces/embeddings       # Upload face embeddings (from device)
```

---

## 9. Key Algorithms

### Duplicate Detection
```
Similarity score = weighted combination of:
  - pHash hamming distance (weight: 0.4)
  - dHash hamming distance (weight: 0.3)
  - EXIF timestamp proximity (weight: 0.2)
  - GPS coordinate proximity (weight: 0.1)

Threshold: similarity > 0.85 → same duplicate group
```

### Face Clustering
```
1. Collect all face embeddings for a trip
2. Compute pairwise cosine similarity matrix
3. Run DBSCAN with:
   - eps: 0.5 (cosine distance threshold)
   - min_samples: 2
4. Each cluster = one person
5. Select representative face = highest confidence + largest bounding box
6. On new photo upload: compare new embeddings against existing cluster centroids
   - If closest centroid distance < 0.5 → assign to cluster
   - Otherwise → new cluster or noise
```

---

## 10. Privacy & Security

- **Face embeddings** are generated on-device (Apple Vision) and only 512-dim float vectors are sent to the server — never raw face crops
- **Photos** are encrypted at rest in S3 (AES-256)
- **Photos in transit** use TLS 1.3
- **Auth** uses Sign in with Apple as primary method
- **Invite links** expire after 30 days or when trip owner disables them
- **Data deletion** — users can delete their account and all associated data (GDPR/CCPA compliant)
- **No third-party analytics** that process photo content
- **Face clusters** are scoped to trips (MVP) — no cross-trip tracking without explicit opt-in

---

## 11. Agent Instructions

### Project Structure
```
dump/
├── ios/                        # iOS app (Xcode project)
│   ├── Dump/
│   │   ├── App/               # App entry point, AppDelegate
│   │   ├── Core/              # Shared utilities, extensions, constants
│   │   ├── Models/            # Swift data models
│   │   ├── Services/          # API client, photo processing, face detection
│   │   │   ├── APIClient.swift
│   │   │   ├── PhotoProcessor.swift
│   │   │   ├── FaceDetector.swift
│   │   │   └── HashGenerator.swift
│   │   ├── ViewModels/        # MVVM view models
│   │   ├── Views/             # SwiftUI views
│   │   │   ├── Auth/
│   │   │   ├── Trips/
│   │   │   ├── Upload/
│   │   │   ├── Gallery/
│   │   │   └── Settings/
│   │   └── Resources/        # Assets, Localizable.strings
│   └── Dump.xcodeproj
│
├── backend/                   # Python FastAPI backend
│   ├── app/
│   │   ├── main.py           # FastAPI app entry
│   │   ├── config.py         # Settings & env vars
│   │   ├── models/           # SQLAlchemy / Pydantic models
│   │   ├── routers/          # API route handlers
│   │   │   ├── auth.py
│   │   │   ├── trips.py
│   │   │   ├── photos.py
│   │   │   └── faces.py
│   │   ├── services/         # Business logic
│   │   │   ├── photo_service.py
│   │   │   ├── hash_service.py
│   │   │   ├── face_service.py
│   │   │   └── storage_service.py
│   │   ├── tasks/            # Celery background tasks
│   │   │   ├── process_photo.py
│   │   │   └── cluster_faces.py
│   │   └── utils/
│   ├── alembic/              # Database migrations
│   ├── tests/
│   ├── requirements.txt
│   ├── Dockerfile
│   └── docker-compose.yml    # PostgreSQL + Redis + MinIO + API
│
├── docs/                     # Additional documentation
├── agent.md                  # This file
└── README.md
```

### Coding Conventions

#### Swift (iOS)
- Use SwiftUI + MVVM architecture
- Prefer Swift Concurrency (async/await) over Combine for new code
- Use `@Observable` (iOS 17+) over `ObservableObject` where possible
- Name files after the primary type they contain
- Group related views in feature folders (Trips/, Gallery/, etc.)
- Use SwiftLint with default rules
- Write doc comments for all public APIs
- Prefer value types (structs/enums) over classes unless reference semantics are needed
- Use dependency injection via environment or init params — no singletons except for shared services

#### Python (Backend)
- Use type hints everywhere
- Use Pydantic v2 models for request/response validation
- Use SQLAlchemy 2.0 style (mapped_column, DeclarativeBase)
- Async endpoints with `async def` — use `asyncpg` as database driver
- Keep route handlers thin — business logic lives in services/
- Background tasks go through Celery, not FastAPI BackgroundTasks (for reliability)
- Use `ruff` for linting and formatting
- Write tests with pytest + httpx (AsyncClient)
- Environment variables via pydantic-settings (never hardcode secrets)

### Commands

```bash
# Backend
cd backend
docker-compose up -d                    # Start PostgreSQL, Redis, MinIO
pip install -r requirements.txt         # Install deps
alembic upgrade head                    # Run migrations
uvicorn app.main:app --reload           # Start dev server
celery -A app.tasks worker --loglevel=info  # Start worker
pytest                                  # Run tests

# iOS
cd ios
open Dump.xcodeproj                     # Open in Xcode
# Or: xcodebuild -scheme Dump -destination 'platform=iOS Simulator,name=iPhone 16'
```

### Development Priorities

When working on this codebase, prioritize in this order:
1. **Correctness** — face clustering and dedup must be accurate. A false negative (missing your photo) is worse than a false positive (showing you a photo you're not in).
2. **Privacy** — never send raw face images to the server. Embeddings only.
3. **Performance** — photo upload and processing should feel fast. Use background processing, show progress, and lazy-load thumbnails.
4. **UX simplicity** — the whole point is to be simpler than the alternatives. If a feature adds cognitive load, cut it.

### Key Design Decisions (do not change without discussion)
- On-device face embedding generation using Apple Vision
- Server-side clustering (not on-device) because it needs all embeddings across all users
- PostgreSQL + pgvector for embedding similarity search
- Photos stored in S3, never in the database
- JWT auth with Sign in with Apple as primary
- Invite codes are 8-char alphanumeric, case-insensitive

---

## 12. Milestones

### M1: Foundation (Week 1-2)
- [ ] Backend: FastAPI project scaffold, Docker setup, database models, migrations
- [ ] Backend: Auth endpoints (register, login, Sign in with Apple)
- [ ] Backend: Trip CRUD + invite code generation/join
- [ ] iOS: Project setup, SwiftUI navigation, auth flow

### M2: Photo Pipeline (Week 3-4)
- [ ] Backend: S3 upload endpoint with presigned URLs
- [ ] Backend: Perceptual hash computation + duplicate detection
- [ ] Backend: Photo metadata extraction (EXIF)
- [ ] iOS: Photo picker with date range filter
- [ ] iOS: Upload queue with progress tracking

### M3: Face Intelligence (Week 5-6)
- [ ] iOS: On-device face detection + embedding generation (Apple Vision)
- [ ] Backend: Embedding storage in pgvector
- [ ] Backend: DBSCAN clustering pipeline
- [ ] Backend: Face cluster API endpoints
- [ ] iOS: Face claiming UI

### M4: Gallery & Polish (Week 7-8)
- [ ] iOS: Personal gallery view (photos I'm in)
- [ ] iOS: Duplicate group view with "best pick" suggestion
- [ ] iOS: Trip feed (all photos, chronological)
- [ ] iOS: Bulk download
- [ ] Backend: Gallery generation endpoint with pagination
- [ ] Testing, bug fixes, performance tuning

### M5: Launch Prep (Week 9-10)
- [ ] App Store assets (screenshots, description, preview video)
- [ ] Privacy policy + terms of service
- [ ] TestFlight beta with friend group
- [ ] Process the actual 1,200 trip photos as validation
- [ ] App Store submission