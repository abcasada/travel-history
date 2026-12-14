//! Saving a file the page made (a report) through the native save dialog.

/// The page's suggested file name, made safe as the dialog's suggestion: no folders, no
/// control or reserved characters, not hidden, at most 120 characters. Only the dialog decides
/// where the file goes.
pub fn suggested_name(name: &str) -> String {
    let cleaned: String = name
        .chars()
        .map(|c| {
            if c.is_control() || "/\\:*?\"<>|".contains(c) {
                '_'
            } else {
                c
            }
        })
        .collect();
    let cleaned = cleaned.trim().trim_start_matches('.').to_string();
    if cleaned.is_empty() {
        "travel-report.txt".into()
    } else {
        cleaned.chars().take(120).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::suggested_name;

    #[test]
    fn suggested_names_stay_names() {
        assert_eq!(suggested_name("report.csv"), "report.csv");
        assert_eq!(suggested_name("../../.bashrc"), "_.._.bashrc");
        assert_eq!(suggested_name("a/b\\c:d"), "a_b_c_d");
        assert_eq!(suggested_name("  "), "travel-report.txt");
        assert_eq!(suggested_name(".hidden"), "hidden");
        assert_eq!(suggested_name(&"x".repeat(300)).len(), 120);
    }
}
