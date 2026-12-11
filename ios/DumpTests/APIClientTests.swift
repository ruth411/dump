import Foundation
import Testing
@testable import Dump

@Suite("API client")
struct APIClientTests {
    @Test func signInSendsAppleTokenNonceAndName() async throws {
        let server = FakeServer { _ in (200, tokensJSON(access: "a1", refresh: "r1", dumpID: nil)) }
        var name = PersonNameComponents()
        name.givenName = "Sam"
        name.familyName = "Lee"
        let tokens = try await client(server).signInWithApple(
            identityToken: "apple-jwt", nonce: "raw-nonce", name: name
        )
        let request = try #require(server.requests.first)
        #expect(request.httpMethod == "POST")
        #expect(request.url?.absoluteString == "https://api.test/api/v1/auth/apple")
        let sent = body(of: request)
        #expect(sent["identity_token"] as? String == "apple-jwt")
        #expect(sent["nonce"] as? String == "raw-nonce")
        let fullName = try #require(sent["full_name"] as? [String: Any])
        #expect(fullName["given_name"] as? String == "Sam")
        #expect(fullName["family_name"] as? String == "Lee")
        #expect(tokens.refreshToken == "r1")
        #expect(tokens.user.dumpId == nil)
        #expect(tokens.user.displayName == "Sam Lee")
    }

    @Test func nonceIsRequestedWithPost() async throws {
        let server = FakeServer { _ in (200, ["nonce": "abc", "expires_in": 600]) }
        let nonce = try await client(server).newNonce()
        #expect(nonce.nonce == "abc")
        #expect(server.count("POST", "/api/v1/auth/nonce") == 1)
    }

    @Test(arguments: [
        (401, ["detail": "Not signed in"] as [String: Any], APIError.unauthorized),
        (403, ["detail": "Choose a Dump ID first"], .forbidden("Choose a Dump ID first")),
        (404, ["detail": "No one has that Dump ID"], .notFound("No one has that Dump ID")),
        (409, ["detail": "Dump ID is taken"], .conflict("Dump ID is taken")),
        (400, ["detail": "You can't add yourself"], .invalid("You can't add yourself")),
        (
            422,
            ["detail": [["msg": "Value error, Use 3-20 lowercase letters", "loc": ["body"]]]],
            .invalid("Use 3-20 lowercase letters")
        ),
        (503, ["detail": "Apple sign-in unavailable"], .unavailable),
        (500, [:], .server(500)),
    ])
    func mapsErrors(_ status: Int, _ reply: [String: Any], _ expected: APIError) async {
        let server = FakeServer { _ in (status, reply) }
        await #expect(throws: expected) {
            _ = try await client(server).newNonce()
        }
    }

    @Test func offlineIsATransportError() async {
        let server = FakeServer { _ in throw URLError(.notConnectedToInternet) }
        do {
            _ = try await client(server).newNonce()
            Issue.record("expected an error")
        } catch let error as APIError {
            guard case .transport = error else {
                Issue.record("got \(error)")
                return
            }
        } catch {
            Issue.record("got \(error)")
        }
    }

    @Test func decodesFriendRequestsWithServerDates() throws {
        let json: [String: Any] = [
            "incoming": [requestJSON(from: userJSON(alexID, "alex"), to: userJSON(samID, "sam"))],
            "outgoing": [],
        ]
        let data = try JSONSerialization.data(withJSONObject: json)
        let requests = try APIClient.decoder.decode(FriendRequests.self, from: data)
        #expect(requests.incoming.first?.fromUser.dumpId == "alex")
        #expect(requests.incoming.first?.status == .pending)
        #expect(requests.incoming.first?.acceptedAt == nil)
    }
}
