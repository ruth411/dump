import Foundation

/// Signed-in album calls (TASK-37): albums are "trips" on the server.
extension Session {
    private struct NewAlbum: Encodable {
        let name: String
        let description: String?
        let dateStart: String
        let dateEnd: String
    }

    private struct UserIDBody: Encodable { let userId: UUID }

    /// Albums I'm in, newest first.
    func albums() async throws -> [Album] {
        try await send("GET", "/api/v1/trips")
    }

    /// I become its owner. Days as YYYY-MM-DD.
    func createAlbum(name: String, description: String?, start: String, end: String) async throws -> Album {
        try await send(
            "POST", "/api/v1/trips",
            body: NewAlbum(name: name, description: description, dateStart: start, dateEnd: end)
        )
    }

    /// 404 if it's gone or I'm no longer in it.
    func album(_ id: UUID) async throws -> Album {
        try await send("GET", "/api/v1/trips/\(id.uuidString)")
    }

    func members(of album: UUID) async throws -> [AlbumMember] {
        try await send("GET", "/api/v1/trips/\(album.uuidString)/members")
    }

    /// Owner only; only friends can be added (422 otherwise).
    func addMember(_ user: UUID, to album: UUID) async throws -> AlbumMember {
        try await send("POST", "/api/v1/trips/\(album.uuidString)/members", body: UserIDBody(userId: user))
    }

    /// Owner only; their photos stay in the album.
    func removeMember(_ user: UUID, from album: UUID) async throws {
        try await sendNoReply("DELETE", "/api/v1/trips/\(album.uuidString)/members/\(user.uuidString)")
    }

    /// Members only; the owner deletes instead. My photos stay.
    func leaveAlbum(_ album: UUID) async throws {
        try await sendNoReply("POST", "/api/v1/trips/\(album.uuidString)/leave")
    }

    /// Owner only: the album and everyone's photos in it.
    func deleteAlbum(_ album: UUID) async throws {
        try await sendNoReply("DELETE", "/api/v1/trips/\(album.uuidString)")
    }
}
