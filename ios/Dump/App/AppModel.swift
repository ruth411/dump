import Foundation
import Observation

/// Where the app is in signing in, and the signed-in person.
@MainActor
@Observable
final class AppModel {
    enum Phase: Equatable {
        /// Deciding what to show.
        case starting
        /// A sign-in is saved; Face ID unlocks it.
        case locked
        /// Show Sign in with Apple.
        case signedOut
        /// Signed in, but no Dump ID yet: ask for one before anything else.
        case needsDumpID(Me)
        /// Signed in with a Dump ID.
        case ready(Me)
    }

    private(set) var phase: Phase = .starting
    /// A problem to show on the current screen.
    var errorMessage: String?
    /// Set from a `dump://user/<id>` link; the Friends tab opens it.
    var pendingFriendLink: String?
    /// Called as sign-out starts, before the server is told: stops uploads
    /// so none goes out as whoever signs in next (TASK-86).
    var onSigningOut: (() -> Void)?

    let client: APIClient
    let session: Session
    private let store: TokenStore

    init(client: APIClient, store: TokenStore) {
        self.client = client
        self.store = store
        session = Session(client: client, store: store)
    }

    /// The signed-in person, once past sign-in.
    var me: Me? {
        switch phase {
        case let .needsDumpID(me), let .ready(me): me
        default: nil
        }
    }

    /// Shows the Face ID screen if a sign-in is saved, else Sign in with Apple.
    func start() async {
        await session.setOnSignedOut { [weak self] in
            await self?.endedByServer()
        }
        phase = store.hasRefreshToken() ? .locked : .signedOut
    }

    /// Face ID releases the saved token; the server swaps it for new tokens.
    func unlock() async {
        errorMessage = nil
        do {
            let token = try await store.readRefreshToken(reason: "Sign in to Dump")
            route(try await session.resume(refreshToken: token))
        } catch is CancellationError {
            // Signed out or in again meanwhile; that newer state stands.
        } catch TokenStoreError.cancelled {
            // Stay here: they can try Face ID again or use Sign in with Apple.
        } catch TokenStoreError.notFound {
            phase = .signedOut
        } catch APIError.unauthorized {
            phase = .signedOut
        } catch let error as APIError {
            errorMessage = error.message
        } catch {
            store.clear()
            phase = .signedOut
        }
    }

    /// Gives up the saved sign-in and shows Sign in with Apple.
    func useAppleInstead() {
        store.clear()
        phase = .signedOut
    }

    /// Finishes Sign in with Apple with the server.
    func completeSignIn(identityToken: String, nonce: String, name: PersonNameComponents?) async {
        errorMessage = nil
        do {
            let tokens = try await client.signInWithApple(
                identityToken: identityToken, nonce: nonce, name: name
            )
            await session.begin(with: tokens)
            route(tokens.user)
        } catch let error as APIError {
            errorMessage = error.message
        } catch {
            errorMessage = APIError.transport("").message
        }
    }

    /// Saves the Dump ID; throws the server's reason when it can't.
    func chooseDumpID(_ raw: String) async throws {
        let me = try await session.chooseDumpID(DumpID.normalize(raw))
        route(me)
    }

    /// Signs out here and on the server.
    func signOut() async {
        onSigningOut?()
        await session.end()
        phase = .signedOut
    }

    /// Opens a `dump://user/<id>` link from a QR code, AirDrop or a message.
    func open(_ url: URL) {
        guard let id = DumpID.id(fromLink: url) else { return }
        pendingFriendLink = id
    }

    private func route(_ me: Me) {
        phase = me.dumpId == nil ? .needsDumpID(me) : .ready(me)
    }

    private func endedByServer() {
        onSigningOut?()
        phase = .signedOut
        errorMessage = "Your sign-in ended. Please sign in again."
    }
}
