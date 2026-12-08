# wingman.ai — Launch Video Brief

Status: future creative direction; produce after the application works.

## Intent

Create a polished, AI-assisted demo and launch film that makes the product immediately understandable and exciting to try. It should feel like a considered software launch, with deliberate pacing, strong visual design, and a satisfying demonstration of something useful happening.

This document records the idea, not a final script or production commitment. Choose the story, claims, branding, and footage from the finished product. Do not build features just to satisfy a speculative video sequence.

## Reference

[LinkedIn launch-video reference supplied by the project owner](https://www.linkedin.com/posts/jonahbsaunders_using-gpt-6-astra-i-created-an-open-source-ugcPost-7529247013209686016-NFfX/)

The reference was successfully opened in a browser and its visual sequence reviewed on 2026-11-19. It is approximately 45 seconds long and presents IC Design Studio, an open-source chip-design application. The observations below concern visuals; audio and the creator's production process were not verified. Use it as inspiration rather than copying its identity or assets.

### Observed visual language

- Product interface panels float at an angle, with perspective shifts, close-ups, and layered compositions.
- Backgrounds alternate between pale off-white and dark navy/teal gradients.
- Large, short captions introduce actions, including “Draw.” and “Measure.”; screens carry the explanation.
- Detailed software views alternate with colorful three-dimensional chip geometry and exploded layers.
- Most capability beats occupy only a few seconds; collaboration and review receive a longer connected sequence.
- Two side-by-side user views make collaboration visible. Version comparison and review interfaces provide concrete product detail.
- The sequence moves through design/simulation, collaboration/review, learning, and a final product-name/repository card.
- This is a compact product montage rather than a presenter-led explanation or a long problem setup.

### How to adapt it to this project

Use the same concise, action-led visual structure with the finished coordinator and personal-agent interfaces. Possible beats include connecting representatives, evaluating an option, changing a preference, revising a proposal, and approving the result. These remain examples, not a locked script.

Use side-by-side private-agent views and a shared proposal to explain the relationship. Animate an actual change through those surfaces. Any abstract objects should clarify participants, proposals, or decisions rather than imitate chip geometry without a reason.

The likely production approach is to composite authentic product captures with controlled motion graphics and typography. AI can help create the editing and animation assets or code; the reference alone does not establish how its creator produced it. Preserve precise interface text instead of relying on generated video to reproduce the application accurately.

## What the viewer should understand

- People have personal agents that can work with their selected information and preferences.
- A group coordinator brings those representatives together around a shared purpose.
- Each person controls what their representative may share and when it must ask them.
- Coordination continues as people change their plans, update information, or answer questions.
- The result is a clear decision or an understandable blocker, not an endless AI conversation.

The film should show why this matters through one concrete experience. Avoid claiming the architecture is better merely because it has multiple agents.

## Suggested format

- **Default concept:** a roughly 45–60 second launch film, close to the reference's compact pacing; extend only when comprehension needs it.
- Use one understandable scenario as the main thread; briefly hint at other supported purposes.
- Combine authentic screen recordings with motion graphics, focused captions, and sound design.
- AI can assist with scripting, visual exploration, animation, narration, editing, and original supporting assets.
- Decide whether narration improves the result; clear on-screen storytelling may be sufficient.
- Plan a landscape master with framing that can support a shorter social cut if useful.
- Choose production tools at the end; no tool, model, or video-generation provider is prescribed here.

## Flexible story structure

| Beat | Purpose | Possible treatment |
| --- | --- | --- |
| Hook | Establish the product or a recognizable tension immediately | A strong product reveal or a very brief glimpse of conflicting plans; avoid a long setup |
| Introduce the product | Establish the idea in a few seconds | Create a group with a purpose; connect its participants |
| Show personal representation | Explain why each agent exists | A person updates a preference or event through private chat |
| Show coordination | Demonstrate actual progress | Representatives evaluate a proposal and surface a specific conflict |
| Introduce a change | Give the story tension and prove adaptability | Someone changes availability or a requirement; the proposal must be reconsidered |
| Resolve | Deliver a concrete payoff | A targeted human answer leads to a revised, explicitly approved outcome |
| Broaden and close | Leave the viewer with the larger idea | Briefly show another supported group purpose, then a clear closing line or action |

These are story functions, not required scenes. Replace them if the final product produces a stronger demonstration. Do not lock in a trip, roommate example, product name, tagline, or dialogue yet.

## Visual and audio direction

Aim for sharp typography, readable product close-ups, floating interface panels, and purposeful perspective transitions. Borrow the reference's contrast between light and dark scenes without committing to its exact palette. Use visual contrast to distinguish private agent interaction from shared group progress. A repeated visual motif can connect people, representatives, and proposals without explaining the entire architecture.

Use animation to clarify an action: a proposal changes, an objection is resolved, or an approval becomes stale. Give important moments enough screen time to register. Sound should support those transitions rather than overwhelm the product.

Avoid generic glowing brains, robot stock footage, dense terminal recordings, walls of chat, and rapid cuts that obscure what happened. The coordinator interface and personal-agent interactions should carry the story.

## Product evidence and boundaries

- Record the final working application with fictional or explicitly authorized demonstration data.
- Use actual behavior for product claims. Decorative animation may simplify presentation but must not imply unimplemented capabilities.
- Distinguish dramatized problem scenes from captured product behavior; do not fabricate approvals or successful runs.
- Show personal records being updated through the agent if that workflow works reliably at launch.
- Describe scoped sharing accurately; avoid promises of absolute privacy or data never leaving a device.
- Do not present an approved proposal as a completed purchase, booking, or other external action unless implemented and demonstrated.
- Use only supported domains and integrations. Do not imply universal model or agent compatibility.
- Use original or appropriately licensed visual and audio assets; retain source and license information.

## Relationship to the capstone

This film is a separate promotional artifact. It does not replace the required 5–10 minute technical demo, which must show actual operation, all claimed advanced features, and a guardrail engaging.

Capture clean footage during final testing so it can support both outputs. The promotional edit can be concise and stylized; the technical demo must preserve enough context to make the implementation evidence assessable.

## Production sequence

1. Review the finished product, evaluation results, and the reference video.
2. Select one truthful, visually clear workflow with a meaningful change and resolution.
3. Write a short creative treatment, draft script, and storyboard against available behavior.
4. Capture real interactions and prepare any supporting motion graphics or generated assets.
5. Edit picture, captions, narration if used, and sound into a coherent first cut.
6. Check readability, factual claims, privacy, asset rights, and comprehension with someone unfamiliar with the project.
7. Export the launch film and retain editable project files, script, captions, and source assets.

## Current cut

- Code in `film/` (Remotion, 1920x1080, 30 fps, 58 seconds); render with `npm run render` in `film/`, output `film/out/wingman.mp4`.
- Act one, a labeled dramatization (about 12 seconds): a chaotic dinner group text drawn as a phone messaging app, shaking only in its last two seconds; on Saturday Alice sends "guess we'll try next week" and nobody answers.
- Turn: a hard cut to a bright, empty screen; after a short pause the wordmark appears, then "Let your wingman handle it."
- Act two, commercial style: angled floating app panels with one short caption per beat. Beats: one request with web search on; a private chat that adds Carol's work dinner to her calendar; joining with sharing choices (reasons off); private checks per person; Kai Ola Sushi in Encinitas found with its source; a note-conflict question Dave answers; the invite card with four exact approvals and Agreed; other plans. Private moments use the dark theme, shared ones the light theme and group color.
- Closes on the calm thread, "Less texting. More dinner." and the wordmark. App scenes are redrawn from the app's tokens and copy rather than screen-recorded.

## Decisions deliberately left open

Branding beyond the name; narration; music; aspect ratios; publication destination; and whether a shorter derivative is worthwhile.

The success test: a viewer unfamiliar with the project can explain what it does, describe one useful outcome they saw, and understand why they might try it.
