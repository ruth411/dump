import CoreImage
import CoreImage.CIFilterBuiltins
import UIKit

/// QR codes for sharing a Dump ID link (TASK-63).
enum QRCode {
    /// A sharp QR image of `text`, at least `size` points wide.
    static func image(for text: String, size: CGFloat = 240) -> UIImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(text.utf8)
        filter.correctionLevel = "M"
        guard let output = filter.outputImage else { return nil }
        let scale = max(1, (size / output.extent.width).rounded(.up))
        let scaled = output.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
        guard let cgImage = CIContext().createCGImage(scaled, from: scaled.extent) else { return nil }
        return UIImage(cgImage: cgImage)
    }
}
