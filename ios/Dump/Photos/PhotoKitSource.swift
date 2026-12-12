import Photos
import UniformTypeIdentifiers

/// Reads a library photo's bytes for upload (TASK-10): the original file, or
/// for an edited photo the edited version, downloading from iCloud if needed.
/// HEIC stays HEIC; the server reads JPEG, PNG and HEIC.
struct PhotoKitSource: PhotoSourcing {
    func file(for asset: LibraryAsset) async throws -> PhotoFile {
        guard let photo = PHAsset.fetchAssets(withLocalIdentifiers: [asset.id], options: nil).firstObject
        else { throw PhotoSourceError.unavailable }
        let resources = PHAssetResource.assetResources(for: photo)
        guard let resource = resources.first(where: { $0.type == .fullSizePhoto })
            ?? resources.first(where: { $0.type == .photo })
        else { throw PhotoSourceError.unavailable }

        let options = PHAssetResourceRequestOptions()
        options.isNetworkAccessAllowed = true
        let buffer = Buffer()
        try await withCheckedThrowingContinuation { (done: CheckedContinuation<Void, Error>) in
            PHAssetResourceManager.default().requestData(
                for: resource, options: options,
                dataReceivedHandler: { buffer.append($0) },
                completionHandler: { error in
                    if error == nil { done.resume() } else { done.resume(throwing: PhotoSourceError.unavailable) }
                }
            )
        }
        let type = UTType(resource.uniformTypeIdentifier)?.preferredMIMEType ?? "application/octet-stream"
        return PhotoFile(filename: resource.originalFilename, contentType: type, data: buffer.data)
    }
}

/// Collects the chunks PhotoKit hands over, from its own queue.
private final class Buffer: @unchecked Sendable {
    private let lock = NSLock()
    private var stored = Data()

    var data: Data { lock.withLock { stored } }

    func append(_ chunk: Data) { lock.withLock { stored.append(chunk) } }
}
