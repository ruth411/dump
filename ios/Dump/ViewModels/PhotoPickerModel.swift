import Foundation
import Observation

/// Choosing photos to add to an album (TASK-9).
///
/// Opens on the album's dates, so the photos from the trip are already
/// there; the dates can be widened or narrowed. Works with limited access too.
@MainActor
@Observable
final class PhotoPickerModel {
    private(set) var access: PhotoAccess?
    private(set) var assets: [LibraryAsset] = []
    private(set) var selection: Set<String> = []
    private(set) var isLoading = false
    private(set) var errorMessage: String?
    /// Midnight starting the first and the last day shown.
    private(set) var startDate: Date
    private(set) var endDate: Date

    private let library: PhotoLibrary
    private let calendar: Calendar

    init(library: PhotoLibrary, start: Date, end: Date, calendar: Calendar = .current) {
        self.library = library
        self.calendar = calendar
        startDate = calendar.startOfDay(for: start)
        endDate = calendar.startOfDay(for: end)
    }

    /// Starts on an album's dates ("2026-06-01"); nil if they're unreadable.
    convenience init?(
        library: PhotoLibrary, tripStart: String, tripEnd: String, calendar: Calendar = .current
    ) {
        guard let interval = TripDates.interval(start: tripStart, end: tripEnd, calendar: calendar),
              let last = calendar.date(byAdding: .day, value: -1, to: interval.end)
        else { return nil }
        self.init(library: library, start: interval.start, end: last, calendar: calendar)
    }

    /// The chosen photos, in the order shown.
    var selectedAssets: [LibraryAsset] {
        assets.filter { selection.contains($0.id) }
    }

    /// Asks for access the first time, then lists the photos in the dates.
    func load() async {
        isLoading = true
        defer { isLoading = false }
        if access == nil {
            access = await library.requestAccess()
        }
        guard access != .denied else {
            assets = []
            selection = []
            return
        }
        guard let after = calendar.date(byAdding: .day, value: 1, to: endDate) else { return }
        let found = await library.photos(in: DateInterval(start: startDate, end: after))
        assets = found.sorted { ($0.createdAt ?? .distantPast) < ($1.createdAt ?? .distantPast) }
        let shown = Set(assets.map(\.id))
        selection = selection.intersection(shown)
    }

    /// Shows other days; photos chosen outside them are let go.
    func setDates(start: Date, end: Date) async {
        let first = calendar.startOfDay(for: start)
        let last = calendar.startOfDay(for: end)
        guard first <= last else {
            errorMessage = "The end date is before the start date."
            return
        }
        errorMessage = nil
        // The date fields report their first value too; that's not a change.
        if first == startDate && last == endDate && access != nil { return }
        startDate = first
        endDate = last
        await load()
    }

    func toggle(_ id: String) {
        if selection.contains(id) {
            selection.remove(id)
        } else if assets.contains(where: { $0.id == id }) {
            selection.insert(id)
        }
    }

    func selectAll() {
        selection = Set(assets.map(\.id))
    }

    func clearSelection() {
        selection = []
    }
}
