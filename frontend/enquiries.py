"""Admin-only contact records. Only confirmed organic counts enter performance."""
from datetime import date, datetime

import streamlit as st

from backend.organic_followup import EVIDENCE, STATUSES, VERIFIED
from backend.organic_scope import REPORT_ZONE
from frontend.client import APIError, call
from frontend.views import table


def tools(base, items, selected, platform, start, end, can_edit, commerce):
    if platform not in ("Facebook", "Instagram", "Meta", "All Organic"):
        return
    st.caption("Verified organic enquiries count genuine conversations by enquiry date. A blank means none verified in the log. "
               "Clicks and purchase status in this log never create sales.")
    if not can_edit:
        st.caption("Organization admins can register product links and log enquiries.")
        return
    posts = {r["id"]: r for r in items if r["source"] in ("facebook", "instagram")}
    route = base + "/content"
    links = commerce.get("registered_links", [])
    try:
        with st.expander("Tracked product link · comments and private messages"):
            if selected not in posts:
                st.info("Choose one Facebook or Instagram post in Organic content above.")
            else:
                item = posts[selected]
                st.write(item["source"].title() + " · " + item["title"])
                st.caption("Use the copy button on a saved link for the selected unpaid post only. Keep variant and discount parameters. Never reuse in ads.")
                with st.form("product-link:" + selected):
                    destination = st.text_input("Okoo product URL", placeholder="https://okoostore.com/products/…")
                    campaign = st.text_input("Campaign identifier (optional)", value=next(iter(item.get("campaigns", [])), ""))
                    if st.form_submit_button("Register product link"):
                        result = call(route + "/product-links", "POST", payload={
                            "item_id": selected, "destination": destination, "campaign": campaign})
                        st.success("Link registered. Copy it below.")
                        st.code(result["url"], language=None)
                for link in links:
                    if link["item_id"] == selected:
                        st.code(link["url"], language=None)
        with st.expander("Manual product enquiries"):
            st.caption("Keep a single record per platform and conversation. Use anonymous references only. "
                       "Leave the post unknown for profile messages without evidence. An order ID is a cross-check only.")
            if not st.checkbox("Open enquiry log", key=f"open-enquiries:{base}"):
                return
            entries = call(route + "/enquiries", params={"start": str(start), "end": str(end)})
            entries = {r["id"]: r for r in entries if not r.get("traffic_source") and (platform in ("Meta", "All Organic") or r["platform"] == platform.lower())}
            organic = [r for r in entries.values() if not r["is_test"] and r["evidence"] in VERIFIED
                       and (selected is None or r["item_id"] == selected)]
            if organic:
                table([{"Enquiry date": r["enquiry_date"], "Platform": r["platform"].title(),
                        "Post": posts.get(r["item_id"], {}).get("title", "Unknown"),
                        "Model / variant": r["model"], "Question": r["category"], "Status": r["status"],
                        "Evidence": r["evidence"], "Discount sent": bool(r.get("discount_code")),
                        "Product link sent": bool(r.get("content_tag"))} for r in organic],
                      download_name=f"organic-enquiries-strict-{platform}-{start}-{end}.csv")
            else:
                st.info("No verified organic enquiries logged for this selection.")
            edit(route, entries, posts, links, platform, start, end)
    except APIError as exc:
        st.warning(str(exc))


def edit(route, entries, posts, links, platform, start, end):
    def label(key):
        r = entries[key]
        return f"{r['enquiry_date']} · {r['platform']} · {r['conversation']}"
    selected = st.selectbox("Administrative record", [None, *entries],
                            format_func=lambda key: label(key) if key else "New enquiry")
    row = entries.get(selected, {})
    key = f"{route}:{selected}:{platform}"
    networks = ["facebook", "instagram"] if platform in ("Meta", "All Organic") else [platform.lower()]
    network = st.selectbox("Enquiry platform", networks, index=networks.index(row.get("platform", networks[0])),
                           format_func=str.title, key="enquiry-platform:" + key)
    post_ids = [None, *(i for i in posts if posts[i]["source"] == network)]
    url_map = {r["content_tag"]: r["url"] for r in links if r["item_id"] in post_ids}
    if row.get("content_tag") and row.get("sent_link") and row["platform"] == network:
        url_map[row["content_tag"]] = row["sent_link"]
    with st.form("enquiry:" + key + network):
        def choice(title, options, field, fmt=str):
            previous = row.get(field)
            return st.selectbox(title, options, index=options.index(previous) if previous in options else 0,
                                format_func=fmt)
        day = st.date_input("Enquiry date · Toronto", date.fromisoformat(row["enquiry_date"]) if row else
                            min(end, datetime.now(REPORT_ZONE).date()))
        conversation = st.text_input("Conversation reference", value=row.get("conversation", ""),
                                     help="Reuse the same reference for the same conversation. Use letters, numbers, dashes, underscores or dots.")
        post = choice("Originating post", post_ids, "item_id",
                      lambda i: posts[i]["title"] + " · " + str(posts[i].get("external_id", i)) if i else "Unknown")
        model = st.text_input("Model or variant requested", row.get("model", ""))
        categories = ["Price", "Size", "Warranty / authenticity", "Availability", "Delivery"]
        if row.get("category") and row["category"] not in categories:
            categories.append(row["category"])
        category = choice("Question category", categories + ["Other"], "category")
        other = st.text_input("Other category, if selected")
        discount = st.text_input("Discount code sent (optional)", row.get("discount_code") or "")
        sent = choice("Tracked product link sent", [None, *url_map], "content_tag",
                      lambda tag: url_map[tag] if tag else "None recorded")
        status = choice("Status", STATUSES, "status")
        order = st.text_input("Verified Shopify order ID (optional)", row.get("order_reference") or "")
        evidence = choice("Attribution evidence", EVIDENCE, "evidence")
        test = st.checkbox("Owner or test activity · exclude from performance", value=row.get("is_test", False))
        genuine = st.checkbox("I confirm a genuine product question was received", value=False)
        if st.form_submit_button("Save enquiry"):
            if not genuine or not conversation.strip() or not model.strip() or (category == "Other" and not other.strip()):
                st.warning("Enter a reference, model and question category, then confirm the conversation.")
                return
            payload = dict(platform=network, enquiry_date=str(day), conversation=conversation, item_id=post,
                           model=model, category=other if category == "Other" else category,
                           discount_code=discount or None, content_tag=sent, status=status,
                           order_reference=order or None, evidence=evidence, is_test=test, genuine=genuine)
            call(route + "/enquiries" + ("/" + selected if selected else ""),
                 "PUT" if selected else "POST", payload=payload)
            st.session_state["flash"] = "Enquiry saved for " + str(day) + "."
            st.rerun()

def paid_tools(base, report, prefix):
    from backend.organic_links import paid_link
    st.subheader("Customer enquiries and tracked links")
    st.caption("Use anonymous conversation references. Verified contacts are separate from Shopify orders.")
    ads = {a["id"]:a for a in report["metadata"]["Ads and creative"]}
    links = st.session_state.setdefault("paid-links:"+base,{})
    networks = ["facebook","instagram"]
    placement = report["scope"]["platform"]
    if placement in networks:
        networks = [placement]
    elif placement != "All Meta placements":
        st.info("Conversation tracking supports Facebook and Instagram.")
        return []
    with st.expander("Product links and manual enquiries"):
        network = st.selectbox("Conversation platform",networks,key=prefix+":network")
        ad = st.selectbox("Originating ad",[None,*ads],format_func=lambda k:(ads[k].get("name") or k)+" · "+k if k else "Unknown",
                          key=prefix+":origin")
        destination = st.text_input("Okoo product URL",key=prefix+":product")
        if ad and destination:
            try:
                campaign = ads[ad].get("campaign_id")
                link = paid_link(destination,network,campaign,ad)
                links[link] = {"Platform":network,"Campaign":campaign,"Ad":ad,"Session link":link}
                st.code(link,language=None)
            except ValueError as exc:
                st.warning(str(exc))
        st.caption("Generated links remain in this session. Only organization admins can record enquiries.")
        with st.form(prefix+":log"):
            day = st.date_input("Enquiry date",date.fromisoformat(report["scope"]["end"]))
            source = st.selectbox("Verified source",["Unknown","Direct","Paid","Organic"])
            category = st.selectbox("Contact method",["Comment","Private message","Manual"])
            ref = st.text_input("Anonymous conversation reference")
            model = st.text_input("Product model")
            verified = st.checkbox("Verified genuine product enquiry")
            if st.form_submit_button("Record enquiry"):
                try:
                    call(base+"/content/marketing-contact","POST",payload=dict(platform=network,traffic_source=source,
                         category=category,conversation=ref,enquiry_date=str(day),model=model,genuine=verified,ad=ad))
                    st.rerun()
                except APIError as exc:
                    st.warning(str(exc))
    return [r for r in links.values() if r["Ad"] in ads and r["Platform"] in networks]
