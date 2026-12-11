import Foundation

/// Signed-in calls: profile and Dump ID (TASK-60), friends (TASK-61).
extension Session {
    private struct DumpIDBody: Encodable { let dumpId: String }
    private struct UserIDBody: Encodable { let userId: UUID }

    func me() async throws -> Me {
        try await send("GET", "/api/v1/me")
    }

    /// Sets the Dump ID once. 409 if taken or already chosen; 422 if invalid.
    func chooseDumpID(_ id: String) async throws -> Me {
        try await send("PUT", "/api/v1/me/dump-id", body: DumpIDBody(dumpId: id))
    }

    /// Exact match only. 404 when no one has it.
    func lookUp(dumpID id: String) async throws -> PublicUser {
        let escaped = id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? id
        return try await send("GET", "/api/v1/users/by-dump-id/\(escaped)")
    }

    /// Asks someone to be friends; accepts theirs if they had already asked.
    func sendFriendRequest(to id: String) async throws -> FriendRequest {
        try await send("POST", "/api/v1/friends/requests", body: DumpIDBody(dumpId: id))
    }

    func friendRequests() async throws -> FriendRequests {
        try await send("GET", "/api/v1/friends/requests")
    }

    func accept(_ request: FriendRequest) async throws -> FriendRequest {
        try await send("POST", "/api/v1/friends/requests/\(request.id.uuidString)/accept")
    }

    func decline(_ request: FriendRequest) async throws {
        try await sendNoReply("POST", "/api/v1/friends/requests/\(request.id.uuidString)/decline")
    }

    func cancel(_ request: FriendRequest) async throws {
        try await sendNoReply("DELETE", "/api/v1/friends/requests/\(request.id.uuidString)")
    }

    func friends() async throws -> [Friend] {
        try await send("GET", "/api/v1/friends")
    }

    func unfriend(_ user: PublicUser) async throws {
        try await sendNoReply("DELETE", "/api/v1/friends/\(user.id.uuidString)")
    }
}
