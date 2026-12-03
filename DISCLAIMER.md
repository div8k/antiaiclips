# AntiAIClips — Disclaimer, limitation of liability and terms of use

_Last updated: 3 December 2026. Applies to AntiAIClips's source code, packages, the Claude Code skill, the documentation, the demo video and any output the software produces. By installing, running or redistributing AntiAIClips you accept these terms. If you do not accept them, do not use the software._

AntiAIClips is free, open-source software maintained by volunteers ("the authors"). It finds media that **other people** published on third-party services, applies an automated scoring and rules engine to it, and saves copies on your computer. It does not own, license, host, clear or vouch for any of that media.

## 1. Not legal advice

Nothing AntiAIClips prints, saves or displays is legal advice. That includes labels like `eligible`, `needs_review` and `excluded`, any "public domain" or license statement, the generated `credits.md`, receipts, manifests, README text and this document. No attorney–client or other professional relationship is created. Copyright, public-domain status, licensing and related rights differ by country and by facts that software cannot see. If the answer matters, ask a qualified lawyer in your jurisdiction.

## 2. Automated rights labels are not clearances

- `eligible` means only that the record a provider returned **at retrieval time** matched a conservative, built-in **product policy** (see `README.md` → *Source and rights policy*). It is not a determination that you may use the asset, and it is not a guarantee, warranty or representation of any kind.
- Provider metadata (Internet Archive, Wikimedia Commons and others) is written by uploaders and volunteers. It can be wrong, incomplete, outdated, contradictory or fraudulent. A license or Public Domain Mark on an upload does not prove the uploader had the right to apply it.
- The US public-domain rule in this version is a date heuristic based on the date the provider records. It does not establish first publication, renewal, restoration, foreign status or the status of a specific restoration, scan, colorization, soundtrack or edit.
- Several uploads of "the same" footage can carry different terms. AntiAIClips keeps each upload's terms separately and never transfers a license between them. You must still check the one you use.
- Terms can change after a search. `pull` re-checks the source record when online, but it cannot detect every change.

## 3. What AntiAIClips does NOT check

AntiAIClips does not assess, and you are solely responsible for: rights of publicity and personality; privacy and data-protection rights of identifiable people; trademarks, logos and trade dress visible in media; moral rights and attribution or integrity requirements beyond the recorded license; underlying works that appear inside the media (artworks, architecture where protected, music, text, other footage); contractual, donor, institutional or archive-specific conditions; government or military insignia rules; cultural-heritage, indigenous or sacred-material restrictions; defamation, false-light or misleading-context risks; content-rating, broadcast or platform rules; export controls; and the terms of service of each provider and platform where you publish.

## 4. Scores and AI output

The Asset Fit Score is a relevance and usability ranking on a 100-point scale. It is **not** a probability that an asset is authentic, accurately dated, correctly described, safe or legally usable. Visual matching uses a third-party machine-learning model (OpenCLIP ViT-B-32, trained on the LAION-2B dataset) that can be wrong, can reflect biases in its training data, and is not reviewed by a human. Dates, places and events attributed to media come from provider records, not from verification by AntiAIClips. Do not rely on AntiAIClips for historical, journalistic or evidentiary accuracy without independent checking.

## 4a. About the name ("AntiAIClips")

The name describes the goal of sourcing real archival media rather than generating it. It is **not** a certification, guarantee or warranty that any result is free of AI-generated, AI-upscaled, AI-colorized, deepfaked or otherwise synthetic or altered content. Archive uploads can contain such content without saying so. The software flags transformations only when the provider's own record mentions them. The software itself uses a machine-learning model to rank results, and it does not create or modify the depicted content beyond the crops, trims and scaling you request. Verify authenticity independently before relying on any asset as genuine.

## 5. Your responsibilities

You agree that you will: (a) independently verify the rights status, license terms, attribution requirements and factual description of every asset before you publish, sell, broadcast or otherwise use it; (b) obtain any permissions, releases or licenses you need; (c) comply with every applicable license (including attribution, share-alike or other conditions), law, and the terms of use and API policies of each provider; (d) not use AntiAIClips to infringe anyone's rights, to mislead, or for any unlawful purpose; and (e) keep the source receipts and credits with your project.

## 6. No warranty

THE SOFTWARE, DOCUMENTATION, DEMO AND ALL OUTPUT ARE PROVIDED "AS IS" AND "AS AVAILABLE", WITH ALL FAULTS AND WITHOUT WARRANTY OF ANY KIND, EXPRESS, IMPLIED OR STATUTORY, INCLUDING WITHOUT LIMITATION ANY WARRANTY OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE, TITLE, NON-INFRINGEMENT, ACCURACY, COMPLETENESS, AVAILABILITY, SECURITY, OR THAT ANY MEDIA IS LAWFUL TO USE. YOU ASSUME THE ENTIRE RISK AS TO THE QUALITY, RESULTS AND USE OF THE SOFTWARE AND OF ANY MEDIA YOU OBTAIN WITH IT.

## 7. Limitation of liability

TO THE MAXIMUM EXTENT PERMITTED BY APPLICABLE LAW, IN NO EVENT SHALL THE AUTHORS, CONTRIBUTORS, MAINTAINERS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY — INCLUDING DIRECT, INDIRECT, INCIDENTAL, SPECIAL, CONSEQUENTIAL, EXEMPLARY OR PUNITIVE DAMAGES, LOSS OF PROFITS, REVENUE, DATA, GOODWILL OR BUSINESS, TAKEDOWNS, CONTENT STRIKES, ACCOUNT SUSPENSIONS, INFRINGEMENT CLAIMS, SETTLEMENTS, LEGAL FEES, OR COSTS OF SUBSTITUTE MEDIA — WHETHER IN CONTRACT, TORT (INCLUDING NEGLIGENCE), STRICT LIABILITY OR OTHERWISE, ARISING FROM OR IN CONNECTION WITH THE SOFTWARE, ITS OUTPUT, ANY MEDIA FOUND OR EXPORTED WITH IT, OR THESE TERMS, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGES. WHERE LIABILITY CANNOT BE EXCLUDED, IT IS LIMITED TO THE AMOUNT YOU PAID FOR THE SOFTWARE, WHICH IS ZERO.

## 8. Indemnity

To the extent permitted by law, you agree to defend, indemnify and hold harmless the authors and contributors from any claim, demand, loss or expense (including reasonable legal fees) arising from your use of AntiAIClips, your use or publication of any media obtained with it, or your breach of these terms or of any third party's rights.

## 9. Third-party services, content and trademarks

AntiAIClips queries public APIs of the Internet Archive and the Wikimedia Foundation (Wikimedia Commons), and may download model weights from Hugging Face. Those services are operated by third parties under their own terms and privacy policies; AntiAIClips is not affiliated with, sponsored by or endorsed by them, or by the Library of Congress, Clypmint, Find Any Footage, Anthropic, LAION or the OpenCLIP project. All names and trademarks belong to their owners and are used only to identify the services. Media you download remains subject to its own terms and to the rights of its owners. The authors do not control, review or take responsibility for third-party content, availability or terms.

## 10. Privacy and network use

AntiAIClips has no telemetry and sends no data to the authors. When you search, your query text and your IP address are sent to the providers above, and media requests go to their servers, under their privacy policies. Visual analysis runs on your computer. Do not put confidential or personal information into briefs.

## 11. Security and files

AntiAIClips downloads files from the internet and runs FFmpeg on them. It sanitises file names, contains writes inside the folder you choose, and treats remote text as untrusted, but no software is free of vulnerabilities. Run it on material and in folders you are comfortable with, keep FFmpeg updated, and review outputs before use.

## 12. Demo media

The demo video in `docs/demo/` contains third-party archival media used under the terms listed in `docs/demo/credits.md`. Those terms apply to that media; the MIT license covers only the project's original code and text.

## 13. General

These terms supplement the MIT License in `LICENSE`; where they overlap, the more protective provision for the authors applies to the extent permitted by law. Some jurisdictions do not allow certain warranty exclusions or liability limits, so some of the above may not apply to you; in that case they apply to the fullest extent allowed. If any provision is held unenforceable, the rest remain in effect. The authors have no obligation to provide support, updates or fixes, and may change these terms in later versions.
