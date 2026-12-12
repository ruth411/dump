import Foundation
import Observation

/// The Albums tab: albums I'm in, and making a new one (TASK-37).
@MainActor
@Observable
final class AlbumsModel {
    private(set) var albums: [Album] = []
    private(set) var isLoading = false
    var errorMessage: String?
    private let session: Session
    private let calendar: Calendar

    init(session: Session, calendar: Calendar = .current) {
        self.session = session
        self.calendar = calendar
    }

    func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            albums = try await session.albums()
            errorMessage = nil
        } catch {
            errorMessage = Self.message(for: error)
        }
    }

    /// Makes an album with me as owner; nil (with `errorMessage`) if it can't.
    /// The days are the ones the dates fall on in this phone's calendar.
    func create(name: String, description: String, start: Date, end: Date) async -> Album? {
        let name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let description = description.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty else {
            errorMessage = "Give the album a name."
            return nil
        }
        guard calendar.startOfDay(for: start) <= calendar.startOfDay(for: end) else {
            errorMessage = "The end date is before the start date."
            return nil
        }
        do {
            let album = try await session.createAlbum(
                name: name,
                description: description.isEmpty ? nil : description,
                start: TripDates.string(from: start, calendar: calendar),
                end: TripDates.string(from: end, calendar: calendar)
            )
            albums.insert(album, at: 0)
            errorMessage = nil
            return album
        } catch {
            errorMessage = Self.message(for: error)
            return nil
        }
    }

    /// Drops an album I left or deleted, without waiting for a reload.
    func forget(_ id: UUID) {
        albums.removeAll { $0.id == id }
    }

    static func message(for error: Error) -> String {
        (error as? APIError)?.message ?? APIError.transport("").message
    }
}
