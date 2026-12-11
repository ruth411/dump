import Foundation
import Observation

/// The Friends tab: friends, requests to me, and requests I sent (TASK-63).
@MainActor
@Observable
final class FriendsModel {
    private(set) var friends: [Friend] = []
    private(set) var incoming: [FriendRequest] = []
    private(set) var outgoing: [FriendRequest] = []
    private(set) var isLoading = false
    var errorMessage: String?
    private let session: Session

    init(session: Session) {
        self.session = session
    }

    /// Loads everything; requests and friends change together.
    func load() async {
        isLoading = true
        defer { isLoading = false }
        await run {
            async let requests = self.session.friendRequests()
            async let friends = self.session.friends()
            let (loadedRequests, loadedFriends) = try await (requests, friends)
            self.incoming = loadedRequests.incoming
            self.outgoing = loadedRequests.outgoing
            self.friends = loadedFriends
        }
    }

    func accept(_ request: FriendRequest) async {
        await run { _ = try await self.session.accept(request) }
        await load()
    }

    func decline(_ request: FriendRequest) async {
        await run { try await self.session.decline(request) }
        await load()
    }

    func cancel(_ request: FriendRequest) async {
        await run { try await self.session.cancel(request) }
        await load()
    }

    /// Albums you share stay shared (TASK-61).
    func unfriend(_ friend: Friend) async {
        await run { try await self.session.unfriend(friend.user) }
        await load()
    }

    private func run(_ work: () async throws -> Void) async {
        do {
            errorMessage = nil
            try await work()
        } catch let error as APIError {
            errorMessage = error.message
        } catch {
            errorMessage = APIError.transport("").message
        }
    }
}
