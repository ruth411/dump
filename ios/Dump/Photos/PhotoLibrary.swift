import Foundation

/// What the person let Dump see in their photo library.
enum PhotoAccess: Equatable, Sendable {
    /// All photos.
    case allowed
    /// Only the photos they picked for Dump; they can share more in Settings.
    case limited
    /// None; they can change that in Settings.
    case denied
}

/// One photo in the library, by its PhotoKit local identifier.
struct LibraryAsset: Hashable, Identifiable, Sendable {
    let id: String
    let createdAt: Date?
}

/// The phone's photo library. PhotoKit on the phone; a fake in tests.
protocol PhotoLibrary: Sendable {
    /// Asks the first time; afterwards answers with the current choice.
    func requestAccess() async -> PhotoAccess
    /// Photos (not videos) taken from `interval.start` up to `interval.end`.
    func photos(in interval: DateInterval) async -> [LibraryAsset]
}

/// An album's dates ("2026-06-01") as moments on this phone (TASK-9).
enum TripDates {
    /// From midnight starting the first day to midnight ending the last day,
    /// in the phone's time zone. Nil if either date is unreadable or reversed.
    static func interval(start: String, end: String, calendar: Calendar = .current) -> DateInterval? {
        guard let first = day(start, calendar), let last = day(end, calendar), first <= last,
              let after = calendar.date(byAdding: .day, value: 1, to: last)
        else { return nil }
        return DateInterval(start: first, end: after)
    }

    /// The day a moment falls on in the phone's calendar, as YYYY-MM-DD.
    static func string(from date: Date, calendar: Calendar = .current) -> String {
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
    }

    /// Midnight starting the day written as YYYY-MM-DD.
    static func day(_ text: String, _ calendar: Calendar) -> Date? {
        let parts = text.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3, text.count == 10 else { return nil }
        let components = DateComponents(year: parts[0], month: parts[1], day: parts[2])
        guard components.isValidDate(in: calendar) else { return nil }
        return calendar.date(from: components)
    }
}
