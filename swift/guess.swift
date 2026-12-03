import Foundation
import AppKit

let checker = NSSpellChecker.shared
while let line = readLine() {
    let w = line.trimmingCharacters(in: .whitespaces)
    if w.isEmpty { continue }
    let g = checker.guesses(forWordRange: NSRange(location: 0, length: (w as NSString).length),
                            in: w, language: "en", inSpellDocumentWithTag: 0) ?? []
    print("\(w)\t\(g.prefix(8).joined(separator: "|"))")
}
