import Foundation
import Testing
@testable import Dump

/// A photo library stand-in: fixed photos, a chosen answer to the access prompt.
final class FakeLibrary: PhotoLibrary, @unchecked Sendable {
    private let lock = NSLock()
    private let access: PhotoAccess
    private let all: [LibraryAsset]
    private var prompts = 0
    private var asked: [DateInterval] = []

    init(access: PhotoAccess = .allowed, photos: [LibraryAsset] = []) {
        self.access = access
        all = photos
    }

    var promptCount: Int { lock.withLock { prompts } }
    var fetches: [DateInterval] { lock.withLock { asked } }

    func requestAccess() async -> PhotoAccess {
        lock.withLock { prompts += 1 }
        return access
    }

    func photos(in interval: DateInterval) async -> [LibraryAsset] {
        lock.withLock { asked.append(interval) }
        return all.filter { asset in
            guard let date = asset.createdAt else { return false }
            return date >= interval.start && date < interval.end
        }
    }
}

private let losAngeles: Calendar = {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = TimeZone(identifier: "America/Los_Angeles")!
    return calendar
}()

/// A moment in Los Angeles time.
private func la(_ day: Int, _ hour: Int = 12, month: Int = 6) -> Date {
    losAngeles.date(from: DateComponents(year: 2026, month: month, day: day, hour: hour))!
}

private func asset(_ id: String, _ date: Date?) -> LibraryAsset {
    LibraryAsset(id: id, createdAt: date)
}

@MainActor
@Suite("Photo picker")
struct PhotoPickerTests {
    @Test func tripDatesCoverWholeDaysInThePhonesTimeZone() throws {
        let interval = try #require(
            TripDates.interval(start: "2026-06-01", end: "2026-06-03", calendar: losAngeles)
        )
        #expect(interval.start == la(1, 0))
        #expect(interval.end == la(4, 0))  // up to, not including, midnight after
    }

    @Test func badTripDatesGiveNoInterval() {
        #expect(TripDates.interval(start: "June 1", end: "2026-06-03", calendar: losAngeles) == nil)
        #expect(TripDates.interval(start: "2026-06-03", end: "2026-06-01", calendar: losAngeles) == nil)
    }

    @Test func opensOnTheTripDatesAndListsThosePhotosOldestFirst() async {
        let library = FakeLibrary(photos: [
            asset("before", la(31, month: 5)),
            asset("late", la(3, 23)),
            asset("early", la(1, 0)),
            asset("after", la(4, 0)),
            asset("undated", nil),
        ])
        let model = PhotoPickerModel(
            library: library, start: la(1), end: la(3), calendar: losAngeles
        )

        await model.load()

        #expect(model.access == .allowed)
        #expect(model.assets.map(\.id) == ["early", "late"])
        #expect(library.fetches == [DateInterval(start: la(1, 0), end: la(4, 0))])
    }

    @Test func deniedAccessFetchesNothing() async {
        let library = FakeLibrary(access: .denied, photos: [asset("a", la(1))])
        let model = PhotoPickerModel(library: library, start: la(1), end: la(3), calendar: losAngeles)

        await model.load()

        #expect(model.access == .denied)
        #expect(model.assets.isEmpty)
        #expect(library.fetches.isEmpty)
    }

    @Test func limitedAccessStillListsTheSharedPhotos() async {
        let library = FakeLibrary(access: .limited, photos: [asset("a", la(1))])
        let model = PhotoPickerModel(library: library, start: la(1), end: la(3), calendar: losAngeles)

        await model.load()

        #expect(model.access == .limited)
        #expect(model.assets.map(\.id) == ["a"])
    }

    @Test func asksForAccessOnlyOnce() async {
        let library = FakeLibrary(photos: [asset("a", la(1))])
        let model = PhotoPickerModel(library: library, start: la(1), end: la(3), calendar: losAngeles)

        await model.load()
        await model.setDates(start: la(2), end: la(3))

        #expect(library.promptCount == 1)
        #expect(library.fetches.count == 2)
    }

    @Test func settingTheSameDaysAgainFetchesNothing() async {
        let library = FakeLibrary(photos: [asset("a", la(1))])
        let model = PhotoPickerModel(library: library, start: la(1), end: la(3), calendar: losAngeles)
        await model.load()

        await model.setDates(start: la(1, 18), end: la(3, 9))

        #expect(library.fetches.count == 1)
    }

    @Test func selectAllToggleAndClear() async {
        let library = FakeLibrary(photos: [asset("a", la(1)), asset("b", la(2)), asset("c", la(3))])
        let model = PhotoPickerModel(library: library, start: la(1), end: la(3), calendar: losAngeles)
        await model.load()

        model.selectAll()
        #expect(model.selection == ["a", "b", "c"])
        model.toggle("b")
        #expect(model.selectedAssets.map(\.id) == ["a", "c"])
        model.toggle("b")
        #expect(model.selectedAssets.map(\.id) == ["a", "b", "c"])
        model.clearSelection()
        #expect(model.selection.isEmpty)
    }

    @Test func narrowingTheDatesDropsSelectedPhotosOutsideThem() async {
        let library = FakeLibrary(photos: [asset("a", la(1)), asset("b", la(3))])
        let model = PhotoPickerModel(library: library, start: la(1), end: la(3), calendar: losAngeles)
        await model.load()
        model.selectAll()

        await model.setDates(start: la(2), end: la(3))

        #expect(model.assets.map(\.id) == ["b"])
        #expect(model.selection == ["b"])
        #expect(model.startDate == la(2, 0))
    }

    @Test func endBeforeStartIsRefused() async {
        let library = FakeLibrary(photos: [asset("a", la(1))])
        let model = PhotoPickerModel(library: library, start: la(1), end: la(3), calendar: losAngeles)
        await model.load()

        await model.setDates(start: la(3), end: la(1))

        #expect(model.errorMessage == "The end date is before the start date.")
        #expect(model.assets.map(\.id) == ["a"])
        #expect(library.fetches.count == 1)
    }

    @Test func tripModelStartsFromTheAlbumDates() async throws {
        let library = FakeLibrary(photos: [asset("a", la(2))])
        let model = try #require(
            PhotoPickerModel(
                library: library, tripStart: "2026-06-01", tripEnd: "2026-06-03", calendar: losAngeles
            )
        )

        await model.load()

        #expect(model.startDate == la(1, 0))
        #expect(model.endDate == la(3, 0))
        #expect(model.assets.map(\.id) == ["a"])
    }
}
