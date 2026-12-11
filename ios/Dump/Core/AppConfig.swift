import Foundation

/// Values set per build configuration (see `DUMP_API_BASE_URL` in the project).
enum AppConfig {
    /// The backend address from Info.plist; a local server when unset.
    static var apiBaseURL: URL {
        let value = Bundle.main.object(forInfoDictionaryKey: "DumpAPIBaseURL") as? String
        return value.flatMap(URL.init(string:)) ?? URL(string: "http://localhost:8000")!
    }
}
