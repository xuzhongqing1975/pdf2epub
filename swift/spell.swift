import Foundation
import AppKit

let checker = NSSpellChecker.shared
while let line = readLine() {
    let w = line.trimmingCharacters(in: .whitespaces)
    if w.isEmpty { continue }
    let r = checker.checkSpelling(of: w, startingAt: 0)
    print("\(w)\t\(r.location == NSNotFound ? 1 : 0)")
}
