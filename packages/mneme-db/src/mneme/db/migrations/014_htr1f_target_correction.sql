-- 014: Correct P30939 target identity and aliases used by triptans.

UPDATE targets
SET gene = 'HTR1F',
    name = '5-hydroxytryptamine receptor 1F',
    family = '5-HT receptor'
WHERE uniprot_id = 'P30939';
