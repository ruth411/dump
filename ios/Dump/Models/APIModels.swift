import Foundation

/// The signed-in person, as `GET /api/v1/me` returns them.
struct Me: Codable, Equatable, Sendable {
    let id: UUID
    let email: String?
    let displayName: String
    let avatarUrl: String?
    /// `nil` until chosen; the app asks for one before anything else.
    let dumpId: String?
}

/// What anyone signed in may see about someone else; never their email.
struct PublicUser: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: UUID
    let dumpId: String
    let displayName: String
    let avatarUrl: String?
}

/// Sign-in result from `/auth/apple` and `/auth/refresh`.
struct TokenResponse: Codable, Equatable, Sendable {
    let accessToken: String
    let refreshToken: String
    let tokenType: String
    let expiresIn: Int
    let user: Me
}

/// A single-use nonce from `POST /api/v1/auth/nonce` (TASK-71).
struct NonceResponse: Codable, Equatable, Sendable {
    let nonce: String
    let expiresIn: Int
}

/// A friend request, or the friendship it became (TASK-61).
struct FriendRequest: Codable, Equatable, Hashable, Identifiable, Sendable {
    enum Status: String, Codable, Sendable { case pending, accepted }

    let id: UUID
    let status: Status
    let fromUser: PublicUser
    let toUser: PublicUser
    let createdAt: Date
    let acceptedAt: Date?
}

/// Pending requests sent to me and by me.
struct FriendRequests: Codable, Equatable, Sendable {
    let incoming: [FriendRequest]
    let outgoing: [FriendRequest]
}

/// One friend and since when.
struct Friend: Codable, Equatable, Hashable, Identifiable, Sendable {
    let user: PublicUser
    let since: Date
    var id: UUID { user.id }
}

/// An album (a trip on the server), as `/api/v1/trips` returns it (TASK-37).
struct Album: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: UUID
    let name: String
    let description: String?
    /// Days as YYYY-MM-DD, with no time zone: the trip's own calendar days.
    let dateStart: String
    let dateEnd: String
    let coverPhotoId: UUID?
    let createdBy: UUID
    let createdAt: Date
}

/// Someone in an album; the owner is the one who created it.
struct AlbumMember: Codable, Equatable, Hashable, Identifiable, Sendable {
    enum Role: String, Codable, Sendable { case owner, member }

    let userId: UUID
    let dumpId: String?
    let displayName: String
    let avatarUrl: String?
    let role: Role
    let joinedAt: Date

    var id: UUID { userId }
}
