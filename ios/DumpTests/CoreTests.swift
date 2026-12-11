import Foundation
import Testing
@testable import Dump

@Suite("Dump IDs")
struct DumpIDTests {
    @Test func normalizesLikeTheServer() {
        #expect(DumpID.normalize("  @Sam_Lee.1 ") == "sam_lee.1")
    }

    @Test(arguments: ["abc", "sam_lee", "s.a.m", String(repeating: "a", count: 20)])
    func acceptsValid(_ id: String) {
        #expect(DumpID.isValid(id))
    }

    @Test(arguments: [
        ("ab", "Use at least 3 characters."),
        (String(repeating: "a", count: 21), "Use at most 20 characters."),
        ("1sam", "Start with a letter."),
        ("_sam", "Start with a letter."),
        ("sam-lee", "Use only letters, numbers, _ and ."),
        ("sam lee", "Use only letters, numbers, _ and ."),
        ("såm", "Use only letters, numbers, _ and ."),
    ])
    func explainsInvalid(_ id: String, _ problem: String) {
        #expect(DumpID.problem(with: id) == problem)
    }

    @Test func linkRoundTrips() {
        let link = DumpID.link(for: "sam_lee")
        #expect(link.absoluteString == "dump://user/sam_lee")
        #expect(DumpID.id(fromLink: link) == "sam_lee")
    }

    @Test(arguments: [
        "https://example.com/user/sam_lee",
        "dump://trip/sam_lee",
        "dump://user/sam_lee/extra",
        "dump://user/1bad",
        "dump://user",
    ])
    func rejectsOtherLinks(_ text: String) {
        #expect(DumpID.id(fromLink: URL(string: text)!) == nil)
    }

    @Test func readsScannedText() {
        #expect(DumpID.id(fromScannedText: "dump://user/sam_lee") == "sam_lee")
        #expect(DumpID.id(fromScannedText: "@Sam_Lee") == "sam_lee")
        #expect(DumpID.id(fromScannedText: "https://evil.example/x") == nil)
        #expect(DumpID.id(fromScannedText: "not a dump id!") == nil)
    }
}

@Suite("Sign-in nonce")
struct NonceTests {
    @Test func hashMatchesTheServer() {
        // hashlib.sha256(b"n-1").hexdigest(), as the backend computes it.
        #expect(Nonce.sha256Hex("n-1") == "51aeea8ffa05d2620d35c87463465885e77df13171d5708746df1a9f36d47f35")
    }
}

@Suite("Server dates")
struct ServerDateTests {
    @Test(arguments: [
        "2026-12-10T12:00:00.123456+00:00",
        "2026-12-10T12:00:00.123+00:00",
        "2026-12-10T12:00:00+00:00",
        "2026-12-10T12:00:00Z",
    ])
    func parsesServerFormats(_ text: String) throws {
        let date = try #require(ServerDate.parse(text))
        #expect(abs(date.timeIntervalSince1970 - 1_796_904_000) < 1)
    }
}
