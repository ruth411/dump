import CoreImage
import Foundation
import Testing
@testable import Dump

@MainActor
@Suite("Friends")
struct FriendsTests {
    private let alex = userJSON(alexID, "alex")
    private let sam = userJSON(samID, "sam")

    private func signedIn(_ server: FakeServer) async throws -> Session {
        let session = Session(client: client(server), store: FakeTokenStore())
        await session.begin(with: try decodeTokens(access: "a", refresh: "r"))
        return session
    }

    @Test func loadsRequestsAndFriends() async throws {
        let kim = userJSON(UUID(), "kim")
        let server = FakeServer { [alex, sam] request in
            switch request.url?.path() {
            case "/api/v1/friends/requests":
                return (200, [
                    "incoming": [requestJSON(from: alex, to: sam)],
                    "outgoing": [requestJSON(from: sam, to: kim)],
                ])
            case "/api/v1/friends":
                return (200, [["user": alex, "since": "2026-12-10T12:00:00+00:00"]])
            default:
                return (404, nil)
            }
        }
        let model = FriendsModel(session: try await signedIn(server))
        await model.load()
        #expect(model.incoming.map(\.fromUser.dumpId) == ["alex"])
        #expect(model.outgoing.map(\.toUser.dumpId) == ["kim"])
        #expect(model.friends.map(\.user.dumpId) == ["alex"])
        #expect(model.errorMessage == nil)
    }

    @Test func acceptPostsToTheRequestThenReloads() async throws {
        let requestID = UUID()
        let server = FakeServer { [alex, sam] request in
            switch (request.httpMethod, request.url?.path()) {
            case ("POST", "/api/v1/friends/requests/\(requestID.uuidString)/accept"):
                return (200, requestJSON(id: requestID, from: alex, to: sam, accepted: true))
            case (_, "/api/v1/friends/requests"):
                return (200, ["incoming": [], "outgoing": []])
            case (_, "/api/v1/friends"):
                return (200, [])
            default:
                return (404, nil)
            }
        }
        let model = FriendsModel(session: try await signedIn(server))
        let data = try JSONSerialization.data(withJSONObject: requestJSON(id: requestID, from: alex, to: sam))
        let request = try APIClient.decoder.decode(FriendRequest.self, from: data)
        await model.accept(request)
        #expect(server.count("POST", "/api/v1/friends/requests/\(requestID.uuidString)/accept") == 1)
        #expect(server.count("GET", "/api/v1/friends") == 1)
    }

    @Test func invalidDumpIDIsExplainedWithoutAsking() async throws {
        let server = FakeServer { _ in (500, nil) }
        let model = AddFriendModel(session: try await signedIn(server), myDumpID: "sam")
        model.query = "1x"
        await model.search()
        #expect(model.state == .failed("Use at least 3 characters."))
        #expect(server.requests.isEmpty)
    }

    @Test func cannotAddYourself() async throws {
        let model = AddFriendModel(session: try await signedIn(FakeServer { _ in (500, nil) }), myDumpID: "sam")
        model.query = "@Sam"
        await model.search()
        #expect(model.state == .failed("That's your own Dump ID."))
    }

    @Test func findsThenSendsARequest() async throws {
        let server = FakeServer { [alex, sam] request in
            switch (request.httpMethod, request.url?.path()) {
            case ("GET", "/api/v1/users/by-dump-id/alex"):
                return (200, alex)
            case ("POST", "/api/v1/friends/requests"):
                #expect(body(of: request)["dump_id"] as? String == "alex")
                return (201, requestJSON(from: sam, to: alex))
            default:
                return (404, ["detail": "No one has that Dump ID"])
            }
        }
        let model = AddFriendModel(session: try await signedIn(server), myDumpID: "sam", initialDumpID: "ALEX")
        await model.search()
        guard case let .found(person) = model.state else {
            Issue.record("state \(model.state)")
            return
        }
        #expect(person.dumpId == "alex")
        await model.send()
        #expect(model.state == .requested(person))
    }

    @Test func askingSomeoneWhoAskedYouMakesFriends() async throws {
        let server = FakeServer { [alex, sam] request in
            request.httpMethod == "GET"
                ? (200, alex)
                : (200, requestJSON(from: alex, to: sam, accepted: true))
        }
        let model = AddFriendModel(session: try await signedIn(server), myDumpID: "sam")
        model.query = "alex"
        await model.search()
        await model.send()
        guard case .friends = model.state else {
            Issue.record("state \(model.state)")
            return
        }
    }

    @Test func unknownDumpIDShowsTheServerReason() async throws {
        let server = FakeServer { _ in (404, ["detail": "No one has that Dump ID"]) }
        let model = AddFriendModel(session: try await signedIn(server), myDumpID: "sam")
        await model.useScanned("dump://user/nobody")
        #expect(model.query == "nobody")
        #expect(model.state == .failed("No one has that Dump ID"))
    }

    @Test func scannedNonDumpCodeIsRefused() async throws {
        let server = FakeServer { _ in (500, nil) }
        let model = AddFriendModel(session: try await signedIn(server), myDumpID: "sam")
        await model.useScanned("https://example.com")
        #expect(model.state == .failed("That QR code isn't a Dump ID."))
        #expect(server.requests.isEmpty)
    }

    #if canImport(UIKit)
    @Test func profileQRCodeCarriesTheDumpLink() throws {
        let link = DumpID.link(for: "sam_lee").absoluteString
        let image = try #require(QRCode.image(for: link))
        let ciImage = try #require(CIImage(image: image))
        let detector = try #require(
            CIDetector(ofType: CIDetectorTypeQRCode, context: nil, options: [CIDetectorAccuracy: CIDetectorAccuracyHigh])
        )
        let found = detector.features(in: ciImage).compactMap { ($0 as? CIQRCodeFeature)?.messageString }
        #expect(found == [link])
    }
    #endif
}

@MainActor
@Suite("Sign-in nonce handling")
struct SignInModelTests {
    @Test func nonceIsUsedOnceAndRefetchedWhenOld() async {
        var clock = Date(timeIntervalSince1970: 0)
        var issued = 0
        let server = FakeServer { _ in (200, ["nonce": "n", "expires_in": 600]) }
        let model = SignInModel(client: client(server), now: { clock })
        #expect(!model.isReady)
        await model.prepare()
        issued += 1
        #expect(model.isReady)
        #expect(model.takeNonce() == "n")
        #expect(model.takeNonce() == nil)
        await model.prepare()
        clock.addTimeInterval(SignInModel.maxAge + 1)
        #expect(!model.isReady)
        #expect(model.takeNonce() == nil)
        #expect(server.count("POST", "/api/v1/auth/nonce") == issued + 1)
    }
}

/// TASK-79: the sign-in screen recovers without being rebuilt.
@MainActor
@Suite("Sign-in screen recovery")
struct SignInRecoveryTests {
    /// Fails the first nonce request (offline), then works.
    private func flakyServer() -> FakeServer {
        let calls = Counter()
        return FakeServer { _ in
            if await calls.next() == 1 { throw URLError(.notConnectedToInternet) }
            return (200, ["nonce": "n", "expires_in": 600])
        }
    }

    @Test func retryAfterAFailedNonceMakesTheButtonUsable() async {
        let model = SignInModel(client: client(flakyServer()))
        await model.prepare()
        #expect(!model.isReady)
        #expect(model.canRetry)
        #expect(model.errorMessage == "Can't reach Dump. Check your connection.")
        await model.prepare()
        #expect(model.isReady)
        #expect(!model.canRetry)
        #expect(model.errorMessage == nil)
    }

    @Test func staleNonceIsRenewedWhenChecked() async {
        var clock = Date(timeIntervalSince1970: 0)
        let server = FakeServer { _ in (200, ["nonce": "n", "expires_in": 600]) }
        let model = SignInModel(client: client(server), now: { clock })
        await model.prepare()
        await model.renewIfNeeded()
        #expect(server.count("POST", "/api/v1/auth/nonce") == 1)  // still fresh
        clock.addTimeInterval(SignInModel.maxAge + 1)
        #expect(!model.isReady)
        await model.renewIfNeeded()
        #expect(model.isReady)
        #expect(server.count("POST", "/api/v1/auth/nonce") == 2)
    }

    @Test func failedNonceIsRetriedWhenChecked() async {
        let model = SignInModel(client: client(flakyServer()))
        await model.prepare()
        await model.renewIfNeeded()
        #expect(model.isReady)
    }
}

actor Counter {
    private var value = 0
    func next() -> Int {
        value += 1
        return value
    }
}

/// TASK-80: a failed action stays explained after the list reloads.
@MainActor
@Suite("Friend action errors")
struct FriendActionErrorTests {
    enum Action: CaseIterable { case accept, decline, cancel, unfriend }

    @Test(arguments: Action.allCases, [true, false])
    func failedActionKeepsItsError(_ action: Action, offline: Bool) async throws {
        let alex = userJSON(alexID, "alex")
        let sam = userJSON(samID, "sam")
        let pending = requestJSON(from: alex, to: sam)
        let server = FakeServer { request in
            switch (request.httpMethod, request.url?.path()) {
            case ("GET", "/api/v1/friends/requests"):
                return (200, ["incoming": [pending], "outgoing": [pending]])
            case ("GET", "/api/v1/friends"):
                return (200, [["user": alex, "since": "2026-12-10T12:00:00+00:00"]])
            default:  // the action itself fails
                if offline { throw URLError(.notConnectedToInternet) }
                return (500, nil)
            }
        }
        let session = Session(client: client(server), store: FakeTokenStore())
        await session.begin(with: try decodeTokens(access: "a", refresh: "r"))
        let model = FriendsModel(session: session)
        await model.load()
        let request = try #require(model.incoming.first)
        let friend = try #require(model.friends.first)
        switch action {
        case .accept: await model.accept(request)
        case .decline: await model.decline(request)
        case .cancel: await model.cancel(request)
        case .unfriend: await model.unfriend(friend)
        }
        let expected = offline
            ? "Can't reach Dump. Check your connection."
            : "Something went wrong (500). Try again."
        #expect(model.errorMessage == expected)
        // The list was still reconciled, and the request is there to retry.
        #expect(server.count("GET", "/api/v1/friends") == 2)
        #expect(model.incoming.map(\.id) == [request.id])
    }

    @Test func successfulActionClearsAnOldError() async throws {
        let alex = userJSON(alexID, "alex")
        let sam = userJSON(samID, "sam")
        let pending = requestJSON(from: alex, to: sam)
        let failNext = Counter()
        let server = FakeServer { request in
            switch (request.httpMethod, request.url?.path()) {
            case ("GET", "/api/v1/friends/requests"):
                return (200, ["incoming": [pending], "outgoing": []])
            case ("GET", "/api/v1/friends"):
                return (200, [])
            default:
                return await failNext.next() == 1 ? (500, nil) : (204, nil)
            }
        }
        let session = Session(client: client(server), store: FakeTokenStore())
        await session.begin(with: try decodeTokens(access: "a", refresh: "r"))
        let model = FriendsModel(session: session)
        await model.load()
        let request = try #require(model.incoming.first)
        await model.decline(request)
        #expect(model.errorMessage != nil)
        await model.decline(request)
        #expect(model.errorMessage == nil)
    }
}
