// Reads one pre-cropped PNG from stdin. This helper has no network or file inputs.
import Foundation
import Vision
import ImageIO

let data = FileHandle.standardInput.readDataToEndOfFile()
guard data.count <= 9_000_000,
      let source = CGImageSourceCreateWithData(data as CFData, nil),
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil),
      image.width * image.height <= 5_000_000 else { exit(2) }

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
// Only a script selector crosses this boundary. No expected text, custom words or network.
request.recognitionLanguages = CommandLine.arguments.dropFirst().first == "--latin" ? ["en-US"] : ["zh-Hans", "en-US"]
request.usesLanguageCorrection = false
request.minimumTextHeight = 0.01
do {
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    let rows: [[String: Any]] = (request.results ?? []).prefix(80).compactMap { item in
        guard let best = item.topCandidates(1).first else { return nil }
        let b = item.boundingBox
        let w = CGFloat(image.width), h = CGFloat(image.height)
        return ["text": best.string, "confidence": best.confidence,
                "bounds": [max(0, Int(w * b.minX)), max(0, Int(h * (1 - b.maxY))),
                           min(image.width, Int(ceil(w * b.maxX))),
                           min(image.height, Int(ceil(h * (1 - b.minY))))]]
    }
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: rows))
} catch { exit(3) }
