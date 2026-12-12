import Foundation
import Testing
@testable import Dump

private let utc: Calendar = {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = TimeZone(identifier: "UTC")!
    return calendar
}()

private func day(_ d: Int, hour: Int = 12) -> Date {
    utc.date(from: DateComponents(year: 2026, month: 6, day: d, hour: hour))!
}

private let kimID = UUID()

/// A pretend album backend with just enough state for the album screens.
final class AlbumBackend: @unchecked Sendable {
    private let lock = NSLock()
    var albums: [[String: Any]] = []
    var members: [String: [[String: Any]]] = [:]
    var friends: [[String: Any]] = [userJSON(alexID, "alex"), userJSON(kimID, "kim")]
    /// Answers for one method and path instead of the usual (status, json).
    var override: [String: (Int, Any?)] = [:]

    func album(id: UUID = UUID(), name: String = "Lisbon", owner: UUID = samID) -> UUID {
        let json: [String: Any] = [
            "id": id.uuidString, "name": name, "description": NSNull(),
            "date_start": "2026-06-01", "date_end": "2026-06-03",
            "cover_photo_id": NSNull(), "created_by": owner.uuidString,
            "created_at": "2026-12-10T12:00:00+00:00",
        ]
        lock.withLock {
            albums.append(json)
            members[id.uuidString] = [memberJSON(owner, owner == samID ? "sam" : "alex", role: "owner")]
            if owner != samID { members[id.uuidString]!.append(memberJSON(samID, "sam", role: "member")) }
        }
        return id
    }

    func memberIDs(_ album: UUID) -> [UUID] {
        lock.withLock { (members[album.uuidString] ?? []).compactMap { UUID(uuidString: $0["user_id"] as! String) } }
    }

    lazy var server = FakeServer { [unowned self] request in self.handle(request) }

    private func handle(_ request: URLRequest) -> (Int, Any?) {
        lock.withLock {
            let method = request.httpMethod ?? "GET"
            let parts = (request.url?.path() ?? "").split(separator: "/").map(String.init)
            if let answer = override["\(method) /" + parts.joined(separator: "/")] { return answer }
            let route = Route(method: method, segments: Array(parts.dropFirst(2)))
            if route.is("GET", "trips") { return (200, albums) }
            if route.is("POST", "trips") {
                var json = body(of: request)
                json["id"] = UUID().uuidString
                json["description"] = json["description"] ?? NSNull()
                json["cover_photo_id"] = NSNull()
                json["created_by"] = samID.uuidString
                json["created_at"] = "2026-12-11T12:00:00+00:00"
                albums.insert(json, at: 0)
                members[json["id"] as! String] = [memberJSON(samID, "sam", role: "owner")]
                return (201, json)
            }
            if let id = route.match("GET", "trips", "*").first {
                return albums.first { $0["id"] as? String == id }.map { (200, $0) }
                    ?? (404, ["detail": "Trip not found"])
            }
            if let id = route.match("DELETE", "trips", "*").first {
                albums.removeAll { $0["id"] as? String == id }
                return (204, nil)
            }
            if let id = route.match("GET", "trips", "*", "members").first {
                return members[id].map { (200, $0) } ?? (404, ["detail": "Trip not found"])
            }
            if let id = route.match("POST", "trips", "*", "members").first {
                let user = body(of: request)["user_id"] as! String
                guard let friend = friends.first(where: { $0["id"] as? String == user }) else {
                    return (422, ["detail": "Only your friends can be added"])
                }
                let member = memberJSON(UUID(uuidString: user)!, friend["dump_id"] as! String, role: "member")
                members[id, default: []].append(member)
                return (201, member)
            }
            let removal = route.match("DELETE", "trips", "*", "members", "*")
            if removal.count == 2 {
                members[removal[0]]?.removeAll { $0["user_id"] as? String == removal[1] }
                return (204, nil)
            }
            if let id = route.match("POST", "trips", "*", "leave").first {
                members[id]?.removeAll { $0["user_id"] as? String == samID.uuidString }
                albums.removeAll { $0["id"] as? String == id }
                return (204, nil)
            }
            if route.is("GET", "friends") {
                return (200, friends.map { ["user": $0, "since": "2026-12-10T12:00:00+00:00"] })
            }
            return (404, ["detail": "Not Found"])
        }
    }
}

/// A request's method and path after /api/v1; "*" in a pattern captures a segment.
struct Route {
    let method: String
    let segments: [String]

    func `is`(_ method: String, _ pattern: String...) -> Bool {
        self.method == method && segments == pattern
    }

    func match(_ method: String, _ pattern: String...) -> [String] {
        guard self.method == method, segments.count == pattern.count else { return [] }
        var captured: [String] = []
        for (segment, part) in zip(segments, pattern) {
            if part == "*" { captured.append(segment) } else if part != segment { return [] }
        }
        return captured
    }
}

func memberJSON(_ id: UUID, _ dumpID: String, role: String) -> [String: Any] {
    [
        "user_id": id.uuidString, "dump_id": dumpID, "display_name": dumpID.capitalized,
        "avatar_url": NSNull(), "role": role, "joined_at": "2026-12-10T12:00:00+00:00",
    ]
}

@MainActor
private func signedIn(_ backend: AlbumBackend) async throws -> Session {
    let session = Session(client: client(backend.server), store: FakeTokenStore())
    await session.begin(with: try decodeTokens(access: "a", refresh: "r"))
    return session
}

// MARK: - Album list and creating albums

@MainActor
@Suite("Albums")
struct AlbumsTests {
    @Test func listsMyAlbumsAsTheServerOrdersThem() async throws {
        let backend = AlbumBackend()
        _ = backend.album(name: "Lisbon")
        _ = backend.album(name: "Tokyo", owner: alexID)
        let model = AlbumsModel(session: try await signedIn(backend))

        await model.load()

        #expect(model.albums.map(\.name) == ["Lisbon", "Tokyo"])
        #expect(model.albums.first?.dateStart == "2026-06-01")
        #expect(model.errorMessage == nil)
    }

    @Test func createSendsTrimmedNameAndTheDaysPicked() async throws {
        let backend = AlbumBackend()
        let model = AlbumsModel(session: try await signedIn(backend), calendar: utc)

        let album = await model.create(name: "  Road trip ", description: "", start: day(1), end: day(3, hour: 23))

        #expect(album?.name == "Road trip")
        let sent = body(of: backend.server.requests.first { $0.httpMethod == "POST" }!)
        #expect(sent["name"] as? String == "Road trip")
        #expect(sent["date_start"] as? String == "2026-06-01")
        #expect(sent["date_end"] as? String == "2026-06-03")
        #expect(sent["description"] == nil)  // empty means none
        #expect(model.albums.map(\.name) == ["Road trip"])
    }

    @Test func createKeepsADescription() async throws {
        let backend = AlbumBackend()
        let model = AlbumsModel(session: try await signedIn(backend), calendar: utc)

        _ = await model.create(name: "Trip", description: " Surf week ", start: day(1), end: day(1))

        let sent = body(of: backend.server.requests.first { $0.httpMethod == "POST" }!)
        #expect(sent["description"] as? String == "Surf week")
    }

    @Test(arguments: [
        ("   ", 1, 3, "Give the album a name."),
        ("Trip", 3, 1, "The end date is before the start date."),
    ])
    func createChecksBeforeSending(_ name: String, _ start: Int, _ end: Int, _ message: String) async throws {
        let backend = AlbumBackend()
        let model = AlbumsModel(session: try await signedIn(backend), calendar: utc)

        let album = await model.create(name: name, description: "", start: day(start), end: day(end))

        #expect(album == nil)
        #expect(model.errorMessage == message)
        #expect(backend.server.requests.isEmpty)
    }

    @Test func createShowsTheServersReason() async throws {
        let backend = AlbumBackend()
        backend.override["POST /api/v1/trips"] = (403, ["detail": "Choose a Dump ID first"])
        let model = AlbumsModel(session: try await signedIn(backend), calendar: utc)

        let album = await model.create(name: "Trip", description: "", start: day(1), end: day(2))

        #expect(album == nil)
        #expect(model.errorMessage == "Choose a Dump ID first")
    }
}

// MARK: - One album

@MainActor
@Suite("Album")
struct AlbumTests {
    @Test func loadsTheAlbumAndItsMembers() async throws {
        let backend = AlbumBackend()
        let id = backend.album()
        let model = AlbumModel(albumID: id, me: samID, session: try await signedIn(backend))

        await model.load()

        #expect(model.album?.name == "Lisbon")
        #expect(model.members.map(\.dumpId) == ["sam"])
        #expect(model.isOwner)
    }

    @Test func aMemberIsNotTheOwner() async throws {
        let backend = AlbumBackend()
        let id = backend.album(owner: alexID)
        let model = AlbumModel(albumID: id, me: samID, session: try await signedIn(backend))

        await model.load()

        #expect(!model.isOwner)
        #expect(model.members.map(\.role) == [.owner, .member])
    }

    @Test func friendsAlreadyInTheAlbumCantBeAddedAgain() async throws {
        let backend = AlbumBackend()
        let id = backend.album()
        let model = AlbumModel(albumID: id, me: samID, session: try await signedIn(backend))
        await model.load()
        await model.add(PublicUser(id: alexID, dumpId: "alex", displayName: "Alex", avatarUrl: nil))

        await model.loadFriends()

        #expect(model.addableFriends.map(\.dumpId) == ["kim"])
    }

    @Test func ownerAddsAFriend() async throws {
        let backend = AlbumBackend()
        let id = backend.album()
        let model = AlbumModel(albumID: id, me: samID, session: try await signedIn(backend))
        await model.load()

        await model.add(PublicUser(id: kimID, dumpId: "kim", displayName: "Kim", avatarUrl: nil))

        #expect(body(of: backend.server.requests.last { $0.httpMethod == "POST" }!)["user_id"] as? String
            == kimID.uuidString)
        #expect(model.members.map(\.dumpId) == ["sam", "kim"])
        #expect(model.errorMessage == nil)
    }

    @Test func refusedAddKeepsTheReasonAfterReloading() async throws {
        let backend = AlbumBackend()
        let id = backend.album()
        let model = AlbumModel(albumID: id, me: samID, session: try await signedIn(backend))
        await model.load()
        let stranger = PublicUser(id: UUID(), dumpId: "zed", displayName: "Zed", avatarUrl: nil)

        await model.add(stranger)

        #expect(model.errorMessage == "Only your friends can be added")
        #expect(model.members.map(\.dumpId) == ["sam"])
    }

    @Test func ownerRemovesAMember() async throws {
        let backend = AlbumBackend()
        let id = backend.album()
        let model = AlbumModel(albumID: id, me: samID, session: try await signedIn(backend))
        await model.load()
        await model.add(PublicUser(id: kimID, dumpId: "kim", displayName: "Kim", avatarUrl: nil))

        await model.remove(try #require(model.members.last))

        #expect(backend.server.count("DELETE", "/api/v1/trips/\(id.uuidString)/members/\(kimID.uuidString)") == 1)
        #expect(model.members.map(\.dumpId) == ["sam"])
    }

    @Test func memberLeaves() async throws {
        let backend = AlbumBackend()
        let id = backend.album(owner: alexID)
        let model = AlbumModel(albumID: id, me: samID, session: try await signedIn(backend))
        await model.load()

        let left = await model.leave()

        #expect(left)
        #expect(backend.server.count("POST", "/api/v1/trips/\(id.uuidString)/leave") == 1)
    }

    @Test func ownerDeletesTheAlbum() async throws {
        let backend = AlbumBackend()
        let id = backend.album()
        let model = AlbumModel(albumID: id, me: samID, session: try await signedIn(backend))
        await model.load()

        let deleted = await model.delete()

        #expect(deleted)
        #expect(backend.server.count("DELETE", "/api/v1/trips/\(id.uuidString)") == 1)
    }

    @Test func failedDeleteSaysWhyAndStays() async throws {
        let backend = AlbumBackend()
        let id = backend.album()
        backend.override["DELETE /api/v1/trips/\(id.uuidString)"] = (500, nil)
        let model = AlbumModel(albumID: id, me: samID, session: try await signedIn(backend))
        await model.load()

        let deleted = await model.delete()

        #expect(!deleted)
        #expect(model.errorMessage == "Something went wrong (500). Try again.")
    }

    @Test func removedFromTheAlbumShowsThat() async throws {
        let backend = AlbumBackend()
        let model = AlbumModel(albumID: UUID(), me: samID, session: try await signedIn(backend))

        await model.load()

        #expect(model.isGone)
        #expect(model.album == nil)
    }
}

// MARK: - Uploads per album

@MainActor
@Suite("Upload center")
struct UploadCenterTests {
    @Test func oneQueuePerAlbumKeptUntilCleared() {
        let center = UploadCenter(
            uploader: FakeUploader { file, _, _ in
                PhotoUploadResult(filename: file.filename, outcome: .accepted, photo: nil, error: nil)
            },
            source: FakeSource()
        )
        let a = UUID(), b = UUID()

        let first = center.queue(for: a)
        #expect(center.queue(for: a) === first)
        #expect(center.queue(for: b) !== first)
        #expect(center.existingQueue(for: a) === first)

        center.removeAll()
        #expect(center.existingQueue(for: a) == nil)
        #expect(center.queue(for: a) !== first)
    }
}
