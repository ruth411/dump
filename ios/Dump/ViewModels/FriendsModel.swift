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
        await act { _ = try await self.session.accept(request) }
    }

    func decline(_ request: FriendRequest) async {
        await act { try await self.session.decline(request) }
    }

    func cancel(_ request: FriendRequest) async {
        await act { try await self.session.cancel(request) }
    }

    /// Albums you share stay shared (TASK-61).
    func unfriend(_ friend: Friend) async {
        await act { try await self.session.unfriend(friend.user) }
    }

    /// Does an action, then reloads so the list matches the server either way.
    /// A failed action's message outlasts the reload (TASK-80): it says why
    /// the request is still there, and the reload's own outcome doesn't.
    private func act(_ action: () async throws -> Void) async {
        let failure = await message { try await action() }
        await load()
        if let failure { errorMessage = failure }
    }

    private func run(_ work: () async throws -> Void) async {
        errorMessage = await message(work)
    }

    /// nil when the work succeeds, else the sentence to show.
    private func message(_ work: () async throws -> Void) async -> String? {
        do {
            try await work()
            return nil
        } catch let error as APIError {
            return error.message
        } catch {
            return APIError.transport("").message
        }
    }
}
