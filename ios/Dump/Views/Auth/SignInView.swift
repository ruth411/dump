import AuthenticationServices
import SwiftUI

/// Sign in with Apple, the only way to sign in (decision 2026-12-08).
struct SignInView: View {
    @Environment(AppModel.self) private var model
    @State private var signIn: SignInModel?
    @State private var usedNonce: String?
    @State private var isSigningIn = false

    var body: some View {
        VStack(spacing: 24) {
            Spacer()
            Text("Dump").font(.largeTitle.bold())
            Text("Dump your trip photos together. Get back the ones you're in.")
                .multilineTextAlignment(.center)
                .foregroundStyle(.secondary)
            Spacer()
            if let message = model.errorMessage ?? signIn?.errorMessage {
                Text(message).foregroundStyle(.red).multilineTextAlignment(.center)
            }
            SignInWithAppleButton(.signIn, onRequest: configure, onCompletion: finish)
                .signInWithAppleButtonStyle(.black)
                .frame(height: 50)
                .disabled(!(signIn?.isReady ?? false) || isSigningIn)
            if isSigningIn { ProgressView() }
        }
        .padding(32)
        .task {
            let model = SignInModel(client: model.client)
            signIn = model
            await model.prepare()
        }
    }

    private func configure(_ request: ASAuthorizationAppleIDRequest) {
        request.requestedScopes = [.fullName, .email]
        usedNonce = signIn?.takeNonce()
        // Apple gets the hash; the server checks the raw nonce against it.
        request.nonce = usedNonce.map(Nonce.sha256Hex)
    }

    private func finish(_ result: Result<ASAuthorization, Error>) {
        let nonce = usedNonce
        usedNonce = nil
        Task {
            defer { Task { await signIn?.prepare() } }
            guard case let .success(authorization) = result,
                  let credential = authorization.credential as? ASAuthorizationAppleIDCredential,
                  let tokenData = credential.identityToken,
                  let token = String(data: tokenData, encoding: .utf8),
                  let nonce
            else {
                if case let .failure(error) = result,
                   (error as? ASAuthorizationError)?.code != .canceled {
                    model.errorMessage = "Sign in with Apple didn't finish. Try again."
                }
                return
            }
            isSigningIn = true
            await model.completeSignIn(identityToken: token, nonce: nonce, name: credential.fullName)
            isSigningIn = false
        }
    }
}
