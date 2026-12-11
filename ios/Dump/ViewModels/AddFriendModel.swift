import Foundation
import Observation

/// Finding someone by exact Dump ID, previewing them, and asking (TASK-63).
@MainActor
@Observable
final class AddFriendModel {
    enum State: Equatable {
        case idle
        case searching
        /// Their public profile, before sending.
        case found(PublicUser)
        case sending(PublicUser)
        /// A request is waiting for them to accept.
        case requested(PublicUser)
        /// They had asked you, so you're friends now.
        case friends(PublicUser)
        case failed(String)
    }

    var query = ""
    private(set) var state = State.idle
    private let session: Session
    private let myDumpID: String?

    init(session: Session, myDumpID: String?, initialDumpID: String? = nil) {
        self.session = session
        self.myDumpID = myDumpID
        query = initialDumpID ?? ""
    }

    /// Looks up the exact Dump ID typed, scanned or opened from a link.
    func search() async {
        let id = DumpID.normalize(query)
        if let problem = DumpID.problem(with: id) {
            state = .failed(problem)
            return
        }
        if id == myDumpID {
            state = .failed("That's your own Dump ID.")
            return
        }
        state = .searching
        do {
            state = .found(try await session.lookUp(dumpID: id))
        } catch let error as APIError {
            state = .failed(error.message)
        } catch {
            state = .failed(APIError.transport("").message)
        }
    }

    /// Sends the request to the person found.
    func send() async {
        guard case let .found(person) = state else { return }
        state = .sending(person)
        do {
            let request = try await session.sendFriendRequest(to: person.dumpId)
            state = request.status == .accepted ? .friends(person) : .requested(person)
        } catch let error as APIError {
            state = .failed(error.message)
        } catch {
            state = .failed(APIError.transport("").message)
        }
    }

    /// Uses a scanned QR code (a Dump link or a plain Dump ID).
    func useScanned(_ text: String) async {
        guard let id = DumpID.id(fromScannedText: text) else {
            state = .failed("That QR code isn't a Dump ID.")
            return
        }
        query = id
        await search()
    }
}
