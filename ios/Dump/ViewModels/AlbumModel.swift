import Foundation
import Observation

/// One album: its details and members (TASK-37). The owner adds friends and
/// removes members, and can delete the album; members can leave (TASK-56).
@MainActor
@Observable
final class AlbumModel {
    let albumID: UUID
    private(set) var album: Album?
    private(set) var members: [AlbumMember] = []
    private(set) var friends: [PublicUser] = []
    private(set) var isLoading = false
    /// The album is gone, or I'm no longer in it.
    private(set) var isGone = false
    var errorMessage: String?
    private let me: UUID
    private let session: Session

    init(albumID: UUID, me: UUID, session: Session) {
        self.albumID = albumID
        self.me = me
        self.session = session
    }

    var isOwner: Bool { album?.createdBy == me }

    /// Friends who aren't in the album yet.
    var addableFriends: [PublicUser] {
        let inAlbum = Set(members.map(\.userId))
        return friends.filter { !inAlbum.contains($0.id) }
    }

    func load() async {
        isLoading = true
        defer { isLoading = false }
        errorMessage = await message {
            async let album = self.session.album(self.albumID)
            async let members = self.session.members(of: self.albumID)
            (self.album, self.members) = try await (album, members)
        }
    }

    /// For "Add people": my friends list.
    func loadFriends() async {
        let failure = await message { self.friends = try await self.session.friends().map(\.user) }
        if let failure { errorMessage = failure }
    }

    func add(_ friend: PublicUser) async {
        await act { _ = try await self.session.addMember(friend.id, to: self.albumID) }
    }

    func remove(_ member: AlbumMember) async {
        await act { try await self.session.removeMember(member.userId, from: self.albumID) }
    }

    /// True once left; the screen then closes.
    func leave() async -> Bool {
        await finish { try await self.session.leaveAlbum(self.albumID) }
    }

    /// True once deleted; the screen then closes.
    func delete() async -> Bool {
        await finish { try await self.session.deleteAlbum(self.albumID) }
    }

    private func finish(_ action: () async throws -> Void) async -> Bool {
        errorMessage = await message(action)
        return errorMessage == nil
    }

    /// Does an action, then reloads; a failed action's reason outlasts the reload.
    private func act(_ action: () async throws -> Void) async {
        let failure = await message(action)
        await load()
        if let failure { errorMessage = failure }
    }

    /// nil when the work succeeds, else the sentence to show. A 404 means
    /// the album is gone for me.
    private func message(_ work: () async throws -> Void) async -> String? {
        do {
            try await work()
            return nil
        } catch APIError.notFound(let reason) {
            if album == nil || reason == "Trip not found" {
                isGone = true
                album = nil
                members = []
                return "This album is gone, or you're no longer in it."
            }
            return reason
        } catch {
            return AlbumsModel.message(for: error)
        }
    }
}
