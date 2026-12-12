import Foundation

/// A multipart/form-data body with file parts (TASK-10).
struct MultipartForm {
    let boundary: String
    private var body = Data()

    init(boundary: String = "dump-\(UUID().uuidString)") {
        self.boundary = boundary
    }

    var contentType: String { "multipart/form-data; boundary=\(boundary)" }

    mutating func addFile(field: String, filename: String, contentType: String, data: Data) {
        // A quote or line break in a name would end the header early.
        let safeName = filename
            .replacingOccurrences(of: "\"", with: "%22")
            .replacingOccurrences(of: "\r", with: "")
            .replacingOccurrences(of: "\n", with: "")
        append("--\(boundary)\r\n")
        append("Content-Disposition: form-data; name=\"\(field)\"; filename=\"\(safeName)\"\r\n")
        append("Content-Type: \(contentType)\r\n\r\n")
        body.append(data)
        append("\r\n")
    }

    /// The body with its closing line.
    func finished() -> Data {
        var done = body
        done.append(Data("--\(boundary)--\r\n".utf8))
        return done
    }

    private mutating func append(_ text: String) {
        body.append(Data(text.utf8))
    }
}
