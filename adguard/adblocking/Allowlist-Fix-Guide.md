# Allowlist Import Issue - Fix Guide

## 🔍 **Problem Identified**

Your allowlist import failed because of a **format mismatch**:

- **❌ What we used**: `@@domain.com` (AdBlock filter rule format)
- **✅ What AdGuard needs**: `domain.com` (plain domain format)

## 🛠️ **Root Cause Analysis**

### The Issue:

- **Denylist**: Worked perfectly (419/427 imported) because it used correct
  format
- **Allowlist**: Failed completely (0/246 imported) because of wrong format
- **AdGuard Expectation**: Allowlist imports expect plain domain names, not
  filter rules

### Why This Happened:

- I initially created the allowlist using AdBlock filter syntax (`@@`)
- AdGuard's allowlist import function expects simple domain names
- The `@@` prefix is for custom filters, not allowlist imports

## ✅ **Solution Applied**

### Files Created:

1. **`Consolidated-Allowlist-Fixed.txt`** - Correctly formatted allowlist
2. **`fix-allowlist-format.py`** - Script to generate the literal-domain allowlist

### Format Comparison:

```
❌ Old Format (Failed):
@@b-graph.facebook.com
@@p.controld.com
@@connect.facebook.com

✅ New Format (Will Work):
b-graph.facebook.com
p.controld.com
connect.facebook.com
```

## 🚀 **Fix Steps**

### Step 1: Back Up and Review Existing Exclusions

Back up existing exclusions and keep any that you still need. Generating a
candidate file does not require deleting or replacing your current list.

### Step 2: Optionally Import Reviewed Website Exclusions

Review the candidate domains before importing. This is a website allowlist:
it disables filtering while you visit an allowlisted site, not for requests to
that site from another page.

1. In AdGuard settings, open **General → Edit Allowlist** and click **"Import"**
2. Select the reviewed `Consolidated-Allowlist-Fixed.txt`. Skip this step if
   there are no exclusions you want to add.
3. Click **"Open"**
4. Verify all domains are accepted (should be 0 invalid)

### Step 3: Generate the Literal-Domain Allowlist (Optional)

To generate the allowlist from your downloaded source files, run this from the
repository root:

```bash
python3 adguard/scripts/fix-allowlist-format.py
```

This writes `Consolidated-Allowlist-Fixed.txt` to `$HOME/Downloads` by default.
See the [consolidation README](../docs/README-Consolidation.md) for accepted
domain formats, skipped rules, and attribution.

## 📊 **Expected Results After Fix**

### Import Statistics Should Show:

- **Total items**: Depends on the source files and their skipped rules
- **Imported items**: Compare against the generated plain-domain count
- **Duplicate items**: 0
- **Invalid items**: 0

### Verification Steps:

1. Check AdGuard Statistics shows blocking activity
2. Visit essential websites (Google, Facebook, etc.)
3. Confirm they load normally (not blocked)
4. Verify tracking domains are still blocked

## 🔧 **Technical Details**

### AdGuard Allowlist Format Requirements:

- One domain per line
- No prefixes or special characters
- UTF-8 encoding
- Comments allowed (lines starting with #)
- No empty lines at end

### What We Fixed:

- Removed `@@` prefix from all domains
- Maintained UTF-8 encoding
- Kept comment structure
- Ensured proper line endings

## ⚠️ **Prevention for Future**

### Remember:

- **Denylist**: Use the anchored `Consolidated-Denylist-Filter.txt` in Custom Filters
- **Allowlist**: Use in "Allowlist" section with plain domain names
- **Format**: Always verify format before importing
- **Test**: Start with small files to verify format

## 📞 **If Issues Persist**

### Check These:

1. File encoding is UTF-8
2. No special characters in domain names
3. AdGuard is updated to latest version
4. File permissions are correct

### Alternative Approach:

If import still fails, you can manually add domains:

1. Open Allowlist tab
2. Click **"+"** button
3. Add domains one by one
4. This is slower but guaranteed to work

---

**🎯 The fix is ready! Your allowlist should import successfully now.**
