import Foundation
import Vision
for path in CommandLine.arguments.dropFirst() {
    let request = VNDetectFaceRectanglesRequest()
    let handler = VNImageRequestHandler(url: URL(fileURLWithPath: path))
    do {
        try handler.perform([request])
        let faces = (request.results ?? []).sorted{$0.boundingBox.width > $1.boundingBox.width}
        if let first = faces.first {
            let b = first.boundingBox
            print(path, faces.count, b.midX, 1.0-b.midY, b.width, b.height, separator:"\t")
        }
    } catch { continue }
}
